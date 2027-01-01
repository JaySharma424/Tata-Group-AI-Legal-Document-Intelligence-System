import os
from datetime import datetime, timezone
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pydantic import AliasChoices, BaseModel, Field

from backend.database import get_db
from backend.models import DocumentModel, ClauseModel, AuditLogModel, PipelineEventModel, UserModel
from backend.api.v1.auth import get_current_user  
from backend.api.v1.admin_auth import check_is_admin

router = APIRouter()

# ==================== PYDANTIC SCHEMAS ====================

class EditedClause(BaseModel):
    id: int
    edited_text: str = Field(
        min_length=1,
        max_length=20000,
        validation_alias=AliasChoices("edited_text", "extracted_text"),
    )


class ReviewActionRequest(BaseModel):
    job_id: str = Field(validation_alias=AliasChoices("job_id", "document_id"))
    action: str = Field(..., pattern="^(ACCEPT|REJECT|EDIT|ESCALATE)$")
    comment: Optional[str] = None
    comments: Optional[str] = None
    file_name: Optional[str] = "Analyzed Document"
    edited_clauses: Optional[List[EditedClause]] = None

class AdminActionRequest(BaseModel):
    job_id: str
    action: str = Field(..., pattern="^(ACCEPT|REJECT|MANUAL_REVIEW)$")
    comments: Optional[str] = ""


# ==================== USER REVIEW & ISOLATED HISTORY ROUTES ====================

@router.get("/history")
async def get_review_history(
    current_user: UserModel = Depends(get_current_user), 
    db: Session = Depends(get_db)
):
    """Returns personal review history strictly isolated by the authenticated user's email."""
    try:
        audits = db.query(AuditLogModel).filter(
            AuditLogModel.user_email == current_user.email
        ).order_by(AuditLogModel.timestamp.desc()).limit(50).all()
    except Exception:
        audits = []

    history_list = []
    for idx, a in enumerate(audits, start=1):
        job_id_val = a.job_id or f"job-{idx}"
        doc = db.query(DocumentModel).filter(DocumentModel.job_id == job_id_val).first()
        file_name_val = getattr(doc, 'filename', None) or getattr(doc, 'file_name', None) or "Analyzed Contract.pdf"
        timestamp_str = a.timestamp.isoformat() if hasattr(a, 'timestamp') and a.timestamp else datetime.now(timezone.utc).isoformat()
        
        history_list.append({
            "id": str(a.id),
            "document_id": job_id_val,
            "file_name": file_name_val,
            "action": a.action.upper(),
            "timestamp": timestamp_str,
            "reviewer_email": a.user_email
        })
        
    return {"history": history_list}


@router.post("/actions")
async def process_review_action(
    payload: ReviewActionRequest, 
    current_user: UserModel = Depends(get_current_user), 
    db: Session = Depends(get_db)
):
    """Processes user review actions (ACCEPT, REJECT, EDIT, ESCALATE) and saves to database."""
    target_job_id = payload.job_id
    doc = db.query(DocumentModel).filter(DocumentModel.job_id == target_job_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    if (
        not check_is_admin(current_user)
        and (doc.business_unit or "").strip().casefold()
        != (current_user.business_unit or "").strip().casefold()
    ):
        raise HTTPException(status_code=403, detail="This document belongs to another business unit.")
    
    action_upper = payload.action.upper()
    comment_text = payload.comment or payload.comments or f"Document reviewed with status: {action_upper}"

    # Once a document has an ACCEPT or REJECT decision, only an administrator
    # may change that decision. This applies to both reviewer and admin decisions.
    current_decision = (doc.review_status or "").strip().upper()
    if current_decision in {"ACCEPT", "REJECT", "ADMIN_ACCEPT", "ADMIN_REJECT"} and not check_is_admin(current_user):
        raise HTTPException(
            status_code=409,
            detail="This document already has a final decision. Only an administrator can change its status.",
        )

    reviewer_roles = {
        "Admin", "General Counsel", "Senior Reviewer",
        "Compliance Officer", "Procurement Specialist", "Legal Analyst",
    }
    if action_upper in {"ACCEPT", "REJECT", "EDIT", "ESCALATE"} and not check_is_admin(current_user) and current_user.role not in reviewer_roles:
        raise HTTPException(status_code=403, detail="Your role is not authorized to finalize this document review.")

    if action_upper == "EDIT":
        if not payload.edited_clauses:
            raise HTTPException(status_code=422, detail="At least one edited clause is required.")
        # Resolve and validate every clause before mutating anything.
        resolved = []
        for updated_clause in payload.edited_clauses:
            db_clause = db.query(ClauseModel).filter(
                ClauseModel.id == updated_clause.id,
                ClauseModel.job_id == target_job_id,
            ).first()
            if not db_clause:
                raise HTTPException(status_code=404, detail="Clause not found in this document.")
            resolved.append((db_clause, updated_clause.edited_text))
        for db_clause, new_text in resolved:
            # Keep extracted_text as immutable source wording.
            db_clause.edited_text = new_text
            db_clause.edited_at = datetime.now(timezone.utc)
            db_clause.edited_by = current_user.id

    # Editing content is not an approval decision; keep the decision status intact.
    if action_upper != "EDIT":
        doc.review_status = action_upper
    if action_upper == "ESCALATE":
        doc.requires_manual_review = True
        doc.review_priority = "HIGH"

    audit_entry = AuditLogModel(
        job_id=target_job_id,
        user_email=current_user.email,
        action=action_upper,
        notes=comment_text,
        reviewer_comment=comment_text,
        escalation_status=(action_upper == "ESCALATE"),
        timestamp=datetime.now(timezone.utc)
    )
    db.add(audit_entry)
    db.commit()

    return {
        "status": "success",
        "job_id": target_job_id,
        "action_recorded": action_upper,
        "message": f"Successfully processed review action '{action_upper}'."
    }


# ==================== ADMIN GOVERNANCE ENDPOINTS ====================

@router.get("/admin/documents")
async def get_admin_all_documents(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Retrieves all documents across ALL users with complete metadata and audit trails."""
    if not check_is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Admin credentials required."
        )

    documents = db.query(DocumentModel).order_by(DocumentModel.created_at.desc()).all()

    result = []
    for doc in documents:
        job_id = doc.job_id
        audit_logs = db.query(AuditLogModel).filter(
            AuditLogModel.job_id == job_id
        ).order_by(AuditLogModel.timestamp.desc()).all()
        latest_pipeline_event = (
            db.query(PipelineEventModel)
            .filter(PipelineEventModel.job_id == job_id)
            .order_by(PipelineEventModel.id.desc())
            .first()
        )
        high_risk_count = db.query(ClauseModel).filter(
            ClauseModel.job_id == job_id,
            ClauseModel.risk_level == "HIGH",
        ).count()
        total_clauses = db.query(ClauseModel).filter(ClauseModel.job_id == job_id).count()

        review_status = doc.review_status or "PENDING_REVIEW"
        if review_status == "PENDING_REVIEW" and audit_logs:
            review_status = audit_logs[0].action

        result.append({
            "job_id": job_id,
            "file_name": doc.filename,
            "uploader_email": doc.uploaded_by or "User",
            "business_unit": doc.business_unit,
            "document_category": doc.document_category,
            "document_type": doc.document_type,
            "confidentiality_level": doc.confidentiality_level,
            "review_priority": doc.review_priority,
            "requires_manual_review": doc.requires_manual_review,
            "created_at": doc.created_at.isoformat() if doc.created_at else None,
            "status": review_status,
            "processing_status": (
                latest_pipeline_event.step
                if latest_pipeline_event and latest_pipeline_event.step in {"COMPLETED", "FAILED"}
                else "PROCESSING" if latest_pipeline_event else "QUEUED"
            ),
            "processing_step": latest_pipeline_event.step if latest_pipeline_event else "QUEUED",
            "processing_progress": latest_pipeline_event.progress if latest_pipeline_event else 0,
            "processing_message": latest_pipeline_event.message if latest_pipeline_event else "Waiting for processing to start.",
            "ocr_confidence": doc.ocr_confidence or 0.0,
            "page_count": doc.pages or 0,
            "high_risk_count": high_risk_count,
            "total_clauses": total_clauses,
            "audit_trail": [
                {
                    "id": log.id,
                    "action": log.action,
                    "user_email": log.user_email,
                    "notes": log.notes or log.reviewer_comment or "",
                    "timestamp": log.timestamp.isoformat() if log.timestamp else None,
                } for log in audit_logs
            ],
        })

    return {"total_documents": len(result), "documents": result}


@router.post("/admin/review/action")
async def execute_admin_review_action(
    payload: AdminActionRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Executes Accept, Reject, or Manual Review on any user document and saves to database."""
    if not check_is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Admin credentials required."
        )

    action_upper = payload.action.upper()
    doc = db.query(DocumentModel).filter(DocumentModel.job_id == payload.job_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    doc.review_status = f"ADMIN_{action_upper}"
    if action_upper == "MANUAL_REVIEW":
        doc.requires_manual_review = True
        doc.review_priority = "HIGH"
    elif action_upper == "ACCEPT":
        doc.requires_manual_review = False

    comment_text = payload.comments or f"Admin ({current_user.email}) action executed: {action_upper}"
    
    audit_entry = AuditLogModel(
        job_id=payload.job_id,
        user_email=current_user.email,
        action=f"ADMIN_{action_upper}",
        notes=comment_text,
        reviewer_comment=comment_text,
        escalation_status=(action_upper == "MANUAL_REVIEW"),
        timestamp=datetime.now(timezone.utc)
    )

    db.add(audit_entry)
    db.commit()

    return {
        "status": "success",
        "job_id": doc.job_id,
        "action_recorded": f"ADMIN_{action_upper}",
        "requires_manual_review": doc.requires_manual_review,
        "message": f"Admin action '{action_upper}' saved to database successfully."
    }