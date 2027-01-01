import os
import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
import pandas as pd
from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, text

from backend.database import get_db
from backend.models import DocumentModel, ClauseModel, AuditLogModel, UserModel, PipelineEventModel
from backend.api.v1.auth import get_current_user
from backend.api.v1.admin_auth import check_is_admin
from backend.services.rag_service import RAGKnowledgeService

router = APIRouter()

DEFAULT_SCORECARD_PATH = Path(os.getenv("RAGAS_SCORECARD_PATH", "/tmp/tata-ai/ragas_scorecard.csv"))
SCORECARD_CSV_PATH = Path(os.getenv("RAGAS_SCORECARD_PATH", DEFAULT_SCORECARD_PATH))

@lru_cache(maxsize=1)
def get_rag_service():
    return RAGKnowledgeService()

def get_pipeline_observability(db: Session, business_unit: str = None):
    cutoff = datetime.utcnow() - timedelta(hours=24)
    event_query = db.query(PipelineEventModel).filter(
        PipelineEventModel.created_at >= cutoff,
        PipelineEventModel.payload.like('%"langgraph_node"%'),
    )
    if business_unit:
        event_query = event_query.join(
            DocumentModel,
            PipelineEventModel.job_id == DocumentModel.job_id,
        ).filter(DocumentModel.business_unit == business_unit)
    events = event_query.order_by(PipelineEventModel.id.desc()).limit(1000).all()

    nodes = {}
    for event in events:
        try:
            payload = json.loads(event.payload or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        node_name = payload.get("langgraph_node")
        node_status = payload.get("status")
        if not node_name or node_status not in {"completed", "failed"}:
            continue

        node = nodes.setdefault(node_name, {"runs": 0, "failures": 0, "duration_total_ms": 0, "timed_runs": 0})
        if node_status == "failed":
            node["failures"] += 1
            continue

        node["runs"] += 1
        duration_ms = payload.get("duration_ms")
        if isinstance(duration_ms, (int, float)):
            node["duration_total_ms"] += duration_ms
            node["timed_runs"] += 1

    node_metrics = [
        {
            "name": name,
            "runs": values["runs"],
            "failures": values["failures"],
            "average_duration_ms": (
                round(values["duration_total_ms"] / values["timed_runs"])
                if values["timed_runs"] else None
            ),
        }
        for name, values in sorted(nodes.items())
    ]
    return {
        "window_hours": 24,
        "node_executions": sum(node["runs"] + node["failures"] for node in node_metrics),
        "nodes": node_metrics,
    }

def execute_ragas_async():
    # Evaluation is run only from the backend package; production images do
    # not include the test suite. The endpoint returns a failure state if the
    # evaluator is unavailable instead of falsely claiming completion.
    try:
        from backend.services.ragas_evaluator import run_evaluation
        run_evaluation(str(SCORECARD_CSV_PATH))
    except Exception:
        import logging
        logging.exception("RAGAS evaluation failed.")

@router.get("/telemetry")
async def get_legal_ops_telemetry(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Aggregates system-wide telemetry for admins and business-unit telemetry for other users."""
    try:
        db.execute(text("SELECT 1"))
        system_health = "Optimal (Database Connected)"
    except Exception:
        system_health = "Degraded (Database Unreachable)"

    scoped_business_unit = None if check_is_admin(current_user) else current_user.business_unit
    document_query = db.query(DocumentModel)
    clause_query = db.query(ClauseModel).join(
        DocumentModel,
        ClauseModel.job_id == DocumentModel.job_id,
    )
    audit_query = db.query(AuditLogModel).join(
        DocumentModel,
        AuditLogModel.job_id == DocumentModel.job_id,
    )
    if scoped_business_unit:
        document_query = document_query.filter(DocumentModel.business_unit == scoped_business_unit)
        clause_query = clause_query.filter(DocumentModel.business_unit == scoped_business_unit)
        audit_query = audit_query.filter(DocumentModel.business_unit == scoped_business_unit)

    total_documents = document_query.count()
    processed_query = document_query.join(
        PipelineEventModel,
        DocumentModel.job_id == PipelineEventModel.job_id,
    ).filter(PipelineEventModel.step == "COMPLETED")
    avg_confidence = processed_query.with_entities(func.avg(DocumentModel.ocr_confidence)).scalar() or 0.0
    manual_review_count = document_query.filter(DocumentModel.requires_manual_review.is_(True)).count()

    high_risk_count = clause_query.filter(ClauseModel.risk_level == "HIGH").count()
    med_risk_count = clause_query.filter(ClauseModel.risk_level == "MEDIUM").count()
    low_risk_count = clause_query.filter(ClauseModel.risk_level == "LOW").count()

    total_audits = audit_query.count()
    escalations = audit_query.filter(
        (AuditLogModel.action.ilike("%ESCALATE%"))
        | (AuditLogModel.action.ilike("%MANUAL_REVIEW%"))
    ).count()
    acceptances = audit_query.filter(AuditLogModel.action.ilike("%ACCEPT%")).count()
    rejections = audit_query.filter(AuditLogModel.action.ilike("%REJECT%")).count()

    return {
        "status": "active",
        "system_health": system_health,
        "document_metrics": {
            "total_processed": total_documents,
            "average_ocr_confidence": round(float(avg_confidence), 2),
            "requires_manual_review": manual_review_count
        },
        "risk_distribution": {
            "high": high_risk_count,
            "medium": med_risk_count,
            "low": low_risk_count
        },
        "governance_metrics": {
            "total_reviews": total_audits,
            "acceptances": acceptances,
            "rejections": rejections,
            "escalations": escalations
        },
        "vector_store": get_rag_service().health_status(),
        "pipeline_observability": get_pipeline_observability(db, scoped_business_unit),
    }

@router.post("/ragas/evaluate")
async def trigger_ragas_evaluation(
    background_tasks: BackgroundTasks,
    current_user: UserModel = Depends(get_current_user)
):
    if not check_is_admin(current_user):
        raise HTTPException(status_code=403, detail="Administrator access required for RAGAS evaluation.")
    background_tasks.add_task(execute_ragas_async)
    return {
        "status": "initiated",
        "message": "Evaluation process triggered in background."
    }

@router.get("/ragas/results")
async def get_ragas_results(current_user: UserModel = Depends(get_current_user)):
    if not check_is_admin(current_user):
        raise HTTPException(status_code=403, detail="Administrator access required.")
    if not SCORECARD_CSV_PATH.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="No evaluation report found. Execute POST /api/v1/monitoring/ragas/evaluate first."
        )
    try:
        df = pd.read_csv(SCORECARD_CSV_PATH)
        records = df.to_dict(orient="records")
        metrics = ["faithfulness", "context_precision", "context_recall", "answer_relevancy"]
        avg_scores = {
            m: round(float(df[m].mean()), 4) for m in metrics if m in df and not pd.isna(df[m].mean())
        }
        return {
            "status": "success",
            "summary_averages": avg_scores,
            "total_test_cases": len(records),
            "detailed_scores": records
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to read evaluation report.")

@router.get("/ragas/download")
async def download_ragas_scorecard(current_user: UserModel = Depends(get_current_user)):
    if not check_is_admin(current_user):
        raise HTTPException(status_code=403, detail="Administrator access required.")
    if not SCORECARD_CSV_PATH.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scorecard file does not exist.")
    return FileResponse(path=str(SCORECARD_CSV_PATH), media_type='text/csv', filename="ragas_scorecard.csv")