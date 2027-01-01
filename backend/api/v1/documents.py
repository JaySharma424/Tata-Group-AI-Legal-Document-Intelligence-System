import os
import uuid
import base64
import asyncio
import json
import re
from datetime import timedelta
from typing import Optional
from fastapi import APIRouter, BackgroundTasks, UploadFile, File, Form, HTTPException, Depends, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from backend.database import SessionLocal, get_db
from backend.models import (
    DocumentModel,
    DocumentPageModel,
    ClauseModel,
    AuditLogModel,
    PipelineEventModel,
    UserModel,
)
from backend.api.v1.auth import ALGORITHM, SECRET_KEY, create_access_token, get_current_user
from backend.api.v1.admin_auth import check_is_admin
from backend.services.llm_config import get_llm_config
from backend.document_pipeline.reporting.docx_remediation_service import DocxRemediationService
from backend.document_pipeline.reporting.report_service import ReportService

router = APIRouter()
docx_remediation_service = DocxRemediationService()
report_service = ReportService()

UPLOAD_DIR = "backend/storage/uploads"
REPORTS_DIR = "backend/storage/reports"
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(REPORTS_DIR, exist_ok=True)

MAX_FILE_SIZE = 15 * 1024 * 1024
ALLOWED_UPLOAD_EXTENSIONS = {".pdf", ".docx", ".txt", ".csv", ".png", ".jpg", ".jpeg"}

def sanitize_text(val: str) -> str:
    return val.replace('\x00', '') if isinstance(val, str) else val

def process_document_task(
    job_id: str,
    file_data_base64: str,
    filename: str,
    user_email: str,
    user_role: str,
    business_unit: str,
) -> None:
    from backend.document_pipeline.workers.document_worker import process_document

    process_document(
        job_id,
        file_data_base64,
        filename,
        user_email,
        user_role,
        business_unit,
    )

def load_pipeline_events(job_id: str, after_id: int) -> list:
    db = SessionLocal()
    try:
        events = (
            db.query(PipelineEventModel)
            .filter(PipelineEventModel.job_id == job_id, PipelineEventModel.id > after_id)
            .order_by(PipelineEventModel.id.asc())
            .all()
        )
        return [
            {
                "id": event.id,
                "job_id": event.job_id,
                "stage": event.stage,
                "step": event.step,
                "progress": event.progress,
                "message": event.message,
                "payload": json.loads(event.payload or "{}"),
                "timestamp": event.created_at.timestamp(),
            }
            for event in events
        ]
    finally:
        db.close()


def _get_accessible_document(db: Session, job_id: str, current_user: UserModel) -> DocumentModel:
    doc = db.query(DocumentModel).filter(DocumentModel.job_id == job_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    if (
        not check_is_admin(current_user)
        and (doc.business_unit or "").strip().casefold()
        != (current_user.business_unit or "").strip().casefold()
    ):
        raise HTTPException(status_code=403, detail="This document belongs to another business unit.")
    return doc


def _pipeline_status(db: Session, job_id: str) -> dict:
    latest_event = (
        db.query(PipelineEventModel)
        .filter(PipelineEventModel.job_id == job_id)
        .order_by(PipelineEventModel.id.desc())
        .first()
    )
    if not latest_event:
        return {
            "processing_status": "QUEUED",
            "processing_step": "QUEUED",
            "processing_stage": 0,
            "processing_progress": 0,
            "processing_message": "Waiting for processing to start.",
        }
    try:
        payload = json.loads(latest_event.payload or "{}")
    except (TypeError, json.JSONDecodeError):
        payload = {}
    processing_status = latest_event.step if latest_event.step in {"COMPLETED", "FAILED"} else "PROCESSING"
    return {
        "processing_status": processing_status,
        "processing_step": latest_event.step,
        "processing_stage": latest_event.stage,
        "processing_progress": latest_event.progress,
        "processing_message": latest_event.message,
        "error_type": payload.get("error_type"),
        "error_message": payload.get("error_message"),
        "failed_stage": payload.get("failed_stage"),
    }


@router.get("/llm-config")
async def get_business_unit_llm_status(
    current_user: UserModel = Depends(get_current_user),
):
    config = get_llm_config(current_user.business_unit)
    return {
        "business_unit": current_user.business_unit,
        "provider": config.get("provider", ""),
        "llm_model": config.get("llm_model", ""),
        "is_configured": bool(config.get("api_key")),
    }


# ---------------------------------------------------------
# REAL-TIME WEBSOCKET STREAMING GATEWAY
# ---------------------------------------------------------
@router.websocket("/ws/{job_id}")
async def websocket_pipeline_endpoint(websocket: WebSocket, job_id: str):
    """Streams persisted pipeline events to the document workspace."""
    await websocket.accept()
    ticket = websocket.query_params.get("ticket", "")
    try:
        claims = jwt.decode(ticket, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        await websocket.close(code=4401)
        return
    if claims.get("scope") != "document-stream" or claims.get("job_id") != job_id:
        await websocket.close(code=4403)
        return

    db = SessionLocal()
    try:
        user = db.query(UserModel).filter(UserModel.email == claims.get("sub")).first()
        doc = db.query(DocumentModel).filter(DocumentModel.job_id == job_id).first()
        if (
            not user
            or not user.is_active
            or getattr(user, "approval_status", "APPROVED") != "APPROVED"
            or not doc
            or (
                not check_is_admin(user)
                and (doc.business_unit or "").strip().casefold()
                != (user.business_unit or "").strip().casefold()
            )
        ):
            await websocket.close(code=4403)
            return
    finally:
        db.close()

    last_event_id = 0
    try:
        while True:
            events = await asyncio.to_thread(load_pipeline_events, job_id, last_event_id)
            for event in events:
                await websocket.send_text(json.dumps(event))
                last_event_id = event["id"]
                if event["step"] in {"COMPLETED", "FAILED"}:
                    await websocket.close()
                    return
            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        return


@router.post("/{job_id}/stream-ticket")
async def create_document_stream_ticket(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _get_accessible_document(db, job_id, current_user)
    ticket = create_access_token(
        {
            "sub": current_user.email,
            "scope": "document-stream",
            "job_id": job_id,
        },
        expires_delta=timedelta(minutes=5),
    )
    return {"ticket": ticket}


# ---------------------------------------------------------
# DOCUMENT UPLOAD & INGESTION
# ---------------------------------------------------------
@router.post("/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    business_unit: str = Form(...),
    document_category: str = Form(...),
    confidentiality_level: str = Form(...),
    review_priority: str = Form(...),
    document_type: str = Form("Unknown"),
    counterparty: Optional[str] = Form(None),
    jurisdiction: Optional[str] = Form(None),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    filename = os.path.basename(file.filename or "").strip()
    extension = os.path.splitext(filename)[1].lower()
    if not filename or extension not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail="Unsupported file type. Upload a PDF, DOCX, TXT, CSV, PNG, or JPEG document.",
        )

    if business_unit.strip().casefold() != current_user.business_unit.strip().casefold():
        raise HTTPException(status_code=403, detail="Documents can only be uploaded to your business unit.")

    business_unit = current_user.business_unit
    active_config = get_llm_config(business_unit)
    active_key = active_config.get("api_key", "")
    if not active_key:
        raise HTTPException(
            status_code=503,
            detail=(
                f"No active extraction provider is configured for {business_unit}. "
                "Ask an administrator to save a provider under All Business Units (default) "
                "or configure an override for this business unit."
            ),
        )
    active_model = active_config.get("llm_model", "")
    active_provider = active_config.get("provider", "")

    job_id = str(uuid.uuid4())
    contents = bytearray()
    while chunk := await file.read(1024 * 1024):
        contents.extend(chunk)
        if len(contents) > MAX_FILE_SIZE:
            raise HTTPException(status_code=413, detail="File size exceeds maximum 15MB limit.")
    if not contents:
        raise HTTPException(status_code=400, detail="The uploaded document is empty.")

    clean_filename = sanitize_text(filename)
    encoded_file_data = base64.b64encode(contents).decode('utf-8')

    db_doc = DocumentModel(
        job_id=job_id,
        filename=clean_filename,
        business_unit=sanitize_text(business_unit),
        document_category=sanitize_text(document_category),
        document_type=sanitize_text(document_type),
        counterparty=sanitize_text(counterparty),
        jurisdiction=sanitize_text(jurisdiction),
        confidentiality_level=sanitize_text(confidentiality_level),
        review_priority=sanitize_text(review_priority),
        uploaded_by=current_user.email,
        llm_model_used=f"{active_provider}:{active_model}",
        api_key_masked="Configured",
        ocr_confidence=0.0,
        pages=0,
        entities_detected=0,
    )
    db.add(db_doc)
    db.commit()

    background_tasks.add_task(
        process_document_task,
        job_id,
        encoded_file_data,
        clean_filename,
        current_user.email,
        current_user.role,
        business_unit,
    )

    return {
        "message": "Document uploaded successfully. Processing in the background.",
        "job_id": job_id,
        "status": "processing"
    }

@router.get("/status/{job_id}")
async def get_document_status(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = _get_accessible_document(db, job_id, current_user)
    pipeline = _pipeline_status(db, job_id)
    processing_status = pipeline["processing_status"]
    if processing_status == "COMPLETED":
        status_value = "completed"
    elif processing_status == "FAILED":
        status_value = "failed"
    else:
        status_value = "processing"
    return {
        "job_id": doc.job_id,
        "status": status_value,
        "filename": doc.filename,
        "ocr_confidence": doc.ocr_confidence,
        "stage": pipeline["processing_stage"],
        "step": pipeline["processing_step"],
        "progress": pipeline["processing_progress"],
        "message": pipeline["processing_message"],
        "error_type": pipeline.get("error_type"),
        "error_message": pipeline.get("error_message"),
        "failed_stage": pipeline.get("failed_stage"),
    }

@router.get("/history")
async def get_document_history(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(DocumentModel)
    if not check_is_admin(current_user):
        query = query.filter(DocumentModel.business_unit == current_user.business_unit)
    
    documents = query.order_by(DocumentModel.created_at.desc()).all()
    result = []
    for doc in documents:
        pipeline = _pipeline_status(db, doc.job_id)
        review_status = doc.review_status or "PENDING_REVIEW"
        if review_status == "PENDING_REVIEW":
            latest_audit = (
                db.query(AuditLogModel)
                .filter(AuditLogModel.job_id == doc.job_id)
                .order_by(AuditLogModel.timestamp.desc())
                .first()
            )
            if latest_audit:
                review_status = latest_audit.action
        result.append({
            "job_id": doc.job_id,
            "filename": doc.filename,
            "business_unit": doc.business_unit,
            "document_category": doc.document_category,
            "confidentiality_level": doc.confidentiality_level,
            "ocr_confidence": doc.ocr_confidence,
            "requires_manual_review": doc.requires_manual_review,
            "pages": doc.pages,
            "entities_detected": doc.entities_detected,
            "created_at": doc.created_at.isoformat() if doc.created_at else None,
            "llm_model_used": doc.llm_model_used,
            "api_key_masked": "Configured" if doc.api_key_masked else "Not configured",
            "processing_status": pipeline["processing_status"],
            "processing_progress": pipeline["processing_progress"],
            "processing_message": pipeline["processing_message"],
            "review_status": review_status,
            "ragas_scores": {
                "faithfulness": doc.ragas_faithfulness,
                "answer_relevancy": doc.ragas_answer_relevancy,
                "context_precision": doc.ragas_context_precision,
                "context_recall": doc.ragas_context_recall
            }
        })
    return result

@router.get("/{document_id}")
async def get_document_details(
    document_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = _get_accessible_document(db, document_id, current_user)

    clauses = db.query(ClauseModel).filter(ClauseModel.job_id == document_id).all()
    pages = (
        db.query(DocumentPageModel)
        .filter(DocumentPageModel.job_id == document_id)
        .order_by(DocumentPageModel.page_number.asc())
        .all()
    )
    page_breakdown = []
    for page in pages:
        page_sections = []
        for clause in clauses:
            page_reference = str(clause.page_reference or "1")
            page_match = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", page_reference)
            start_page = int(page_match.group(1)) if page_match else 1
            end_page = int(page_match.group(2) or start_page) if page_match else 1
            if start_page <= page.page_number <= end_page:
                page_sections.append({
                    "clause_type": clause.clause_type,
                    "extracted_text": clause.extracted_text,
                    "page_reference": page_reference,
                    "rag_reference_used": clause.rag_reference_used,
                })
        page_breakdown.append({
            "page": page.page_number,
            "ocr_confidence": page.ocr_confidence,
            "extracted_text": page.extracted_text,
            "sections": page_sections,
        })

    return {
        "document": {
            "job_id": doc.job_id,
            "filename": doc.filename,
            "business_unit": doc.business_unit,
            "category": doc.document_category,
            "created_at": str(doc.created_at),
            "ocr_confidence": doc.ocr_confidence,
            "pages": doc.pages,
            "pages_processed": doc.pages,
            "entities_detected": doc.entities_detected,
            "llm_model_used": doc.llm_model_used,
            "api_key_masked": "Configured" if doc.api_key_masked else "Not configured",
            "ragas_faithfulness": doc.ragas_faithfulness,
            "ragas_answer_relevancy": doc.ragas_answer_relevancy,
            "ragas_context_precision": doc.ragas_context_precision,
            "ragas_context_recall": doc.ragas_context_recall,
            "page_breakdown": page_breakdown,
        },
        "clauses": [
            {
                "id": c.id,
                "clause_type": c.clause_type,
                "extracted_text": c.extracted_text,
                "edited_text": c.edited_text,
                "confidence_score": c.confidence_score,
                "risk_level": c.risk_level,
                "risk_rationale": c.risk_rationale,
                "involved_party": c.involved_party,
                "rag_reference_used": c.rag_reference_used,
                "page_reference": str(c.page_reference or "1"),
                "obligation_owner": c.obligation_owner,
                "recommended_action": c.recommended_action,
                "proposed_redline": c.proposed_redline
            }
            for c in clauses
        ]
    }

@router.get("/{job_id}/export-remediation-docx")
async def export_remediation_docx(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = _get_accessible_document(db, job_id, current_user)
    clauses = db.query(ClauseModel).filter(ClauseModel.job_id == job_id).all()

    doc_data = {"job_id": doc.job_id, "filename": doc.filename}
    clause_list = [
        {
            "clause_type": c.clause_type,
            "extracted_text": c.extracted_text,
            "accepted_text": c.edited_text,
            "risk_level": c.risk_level,
            "risk_rationale": c.risk_rationale,
            "rag_reference_used": c.rag_reference_used or "N/A",
            "proposed_redline": c.proposed_redline
        }
        for c in clauses
    ]

    safe_filename = sanitize_text(doc.filename).replace(" ", "_")
    docx_path = os.path.join(REPORTS_DIR, f"Schedule_of_Deviations_{job_id}_{safe_filename}.docx")
    docx_remediation_service.generate_schedule_of_deviations(doc_data, clause_list, docx_path)

    return FileResponse(
        docx_path,
        media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        filename=f"Schedule_of_Deviations_{safe_filename}.docx"
    )

@router.get("/{job_id}/export-pdf")
async def export_document_pdf(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = _get_accessible_document(db, job_id, current_user)

    clauses = db.query(ClauseModel).filter(ClauseModel.job_id == job_id).all()
    audits = db.query(AuditLogModel).filter(AuditLogModel.job_id == job_id).all()

    doc_data = {
        "job_id": doc.job_id,
        "filename": doc.filename,
        "business_unit": doc.business_unit,
        "ocr_confidence": doc.ocr_confidence,
        "pages": doc.pages
    }
    clause_list = [
        {
            "clause_type": c.clause_type,
            "extracted_text": c.extracted_text,
            "accepted_text": c.edited_text,
            "risk_level": c.risk_level,
            "risk_rationale": c.risk_rationale,
            "rag_reference_used": c.rag_reference_used or "N/A",
            "proposed_redline": c.proposed_redline,
        }
        for c in clauses
    ]
    audit_list = [
        {
            "reviewer": a.user_email,
            "action": a.action,
            "comments": a.notes or a.reviewer_comment or "",
            "timestamp": a.timestamp.isoformat() if a.timestamp else "",
        }
        for a in audits
    ]

    safe_filename = sanitize_text(doc.filename).replace(" ", "_")
    pdf_path = os.path.join(REPORTS_DIR, f"Audit_Report_{job_id}_{safe_filename}.pdf")
    report_service.generate_compliance_pdf(doc_data, clause_list, audit_list, pdf_path)

    return FileResponse(pdf_path, media_type='application/pdf', filename=f"Audit_Report_{safe_filename}.pdf")