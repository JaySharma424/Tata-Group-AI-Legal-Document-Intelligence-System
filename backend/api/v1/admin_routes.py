from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.v1.admin_auth import check_is_admin, is_owner_admin_email
from backend.api.v1.auth import get_current_user, normalize_business_unit
from backend.database import get_db
from backend.models import (
    UserModel, DocumentModel, ClauseModel, AuditLogModel,
    PipelineEventModel, DocumentPageModel,
)
from backend.document_pipeline.clause_extraction.reasoning_service import (
    _extract_text_content,
    sanitize_provider_error,
)
from backend.services.llm_config import (
    DEFAULT_PROVIDER_SCOPE,
    create_chat_model,
    invoke_nvidia_chat_completion,
    get_business_unit_llm_configs,
    get_business_unit_provider_config,
    get_gcp_default_llm_config,
    use_gcp_default_for_business_unit,
    set_global_default_from_business_unit,
    use_global_default_for_business_unit,
    get_llm_config,
    update_business_unit_llm_config,
)


def require_admin_user(current_user: UserModel = Depends(get_current_user)) -> UserModel:
    if not check_is_admin(current_user):
        raise HTTPException(status_code=403, detail="Administrator access required.")
    return current_user


def require_owner_user(current_user: UserModel = Depends(get_current_user)) -> UserModel:
    if not is_owner_admin_email(current_user.email):
        raise HTTPException(status_code=403, detail="Only the account owner can approve users.")
    return current_user


router = APIRouter(dependencies=[Depends(require_admin_user)])


def normalize_provider_scope(value: str) -> str:
    normalized = (value or "").strip()
    if normalized.casefold() in {
        DEFAULT_PROVIDER_SCOPE.casefold(),
        "all business units",
        "all business units (default)",
        "global default",
    }:
        return DEFAULT_PROVIDER_SCOPE
    return normalize_business_unit(normalized, allow_unknown=True)


class LLMConfigRequest(BaseModel):
    business_unit: str = Field(min_length=1, max_length=100)
    provider: Literal["nvidia", "gemini", "openai", "claude"]
    api_key: Optional[str] = Field(default=None, max_length=500)
    llm_model: str = Field(min_length=1, max_length=200)

class UserStatusRequest(BaseModel):
    is_active: bool


class UserApprovalRequest(BaseModel):
    role: Literal[
        "Admin",
        "General Counsel",
        "Senior Reviewer",
        "Compliance Officer",
        "Procurement Specialist",
        "Legal Analyst",
    ] = "Compliance Officer"


@router.get("/admin/user-approvals")
async def get_pending_user_approvals(
    current_user: UserModel = Depends(require_owner_user),
    db: Session = Depends(get_db),
):
    pending_users = (
        db.query(UserModel)
        .filter(UserModel.approval_status == "PENDING")
        .order_by(UserModel.created_at.asc())
        .all()
    )
    return {
        "users": [
            {
                "id": user.id,
                "full_name": user.full_name,
                "email": user.email,
                "business_unit": user.business_unit,
                "requested_role": user.role,
                "created_at": user.created_at,
            }
            for user in pending_users
        ]
    }


@router.post("/admin/user-approvals/{user_id}/approve")
async def approve_pending_user(
    user_id: int,
    request: UserApprovalRequest,
    current_user: UserModel = Depends(require_owner_user),
    db: Session = Depends(get_db),
):
    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User registration not found.")
    if user.approval_status != "PENDING":
        raise HTTPException(status_code=409, detail="This user is no longer awaiting approval.")

    user.approval_status = "APPROVED"
    # The designated owner must never be downgraded by an approval form.
    user.role = "Admin" if is_owner_admin_email(user.email) else request.role
    user.is_active = True
    user.approved_by = current_user.email
    user.approved_at = datetime.utcnow()
    db.commit()
    db.refresh(user)
    return {
        "status": "approved",
        "user": {
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "business_unit": user.business_unit,
            "role": user.role,
            "approval_status": user.approval_status,
            "approved_by": user.approved_by,
            "approved_at": user.approved_at,
        },
        "message": f"{user.email} can now sign in with the {user.role} role.",
    }


@router.post("/admin/user-approvals/{user_id}/reject")
async def reject_pending_user(
    user_id: int,
    current_user: UserModel = Depends(require_owner_user),
    db: Session = Depends(get_db),
):
    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User registration not found.")
    if is_owner_admin_email(user.email):
        raise HTTPException(status_code=403, detail="The owner account cannot be rejected.")
    if user.approval_status != "PENDING":
        raise HTTPException(status_code=409, detail="Only pending registrations can be rejected.")

    rejected_email = user.email
    # UserModel cascades associated session rows on deletion. Pending accounts
    # cannot authenticate or create documents, so their registration data and
    # any associated login sessions are removed together.
    db.delete(user)
    db.commit()
    return {
        "status": "rejected",
        "deleted_user": rejected_email,
        "message": f"Rejected registration for {rejected_email} was permanently deleted.",
    }


@router.get("/admin/llm-config")
async def get_config(business_unit: str = Query(min_length=1, max_length=100)):
    selected_business_unit = normalize_provider_scope(business_unit)
    providers = get_business_unit_llm_configs(selected_business_unit)
    effective_config = get_llm_config(selected_business_unit)
    default_config = get_gcp_default_llm_config()
    global_default = (
        get_llm_config(DEFAULT_PROVIDER_SCOPE)
        if selected_business_unit != DEFAULT_PROVIDER_SCOPE
        else effective_config
    )
    return {
        "status": "success",
        "business_unit": selected_business_unit,
        "provider": effective_config.get("provider", ""),
        "llm_model": effective_config.get("llm_model", ""),
        "is_configured": bool(effective_config.get("is_configured")),
        "config_source": effective_config.get("config_source", "unconfigured"),
        "inherited_from": effective_config.get("inherited_from"),
        "gcp_default_available": bool(default_config["is_configured"]),
        "global_default_available": bool(global_default.get("is_configured")),
        "global_default_provider": global_default.get("provider", ""),
        "providers": providers,
    }


@router.post("/admin/llm-config")
async def update_config(req: LLMConfigRequest):
    try:
        updated = update_business_unit_llm_config(
            business_unit=normalize_provider_scope(req.business_unit),
            provider=req.provider,
            llm_model=req.llm_model,
            api_key=req.api_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Provider-key encryption is unavailable. Configure the backend encryption secret.",
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Failed to update provider configuration.") from exc

    return {
        "status": "success",
        "message": "Business-unit provider configuration saved.",
        "data": updated,
    }


@router.post("/admin/llm-config/set-global-default")
async def set_global_default(business_unit: str = Query(min_length=1, max_length=100)):
    selected_business_unit = normalize_provider_scope(business_unit)
    if selected_business_unit == DEFAULT_PROVIDER_SCOPE:
        raise HTTPException(status_code=400, detail="Choose a configured business unit to copy from.")
    try:
        result = set_global_default_from_business_unit(selected_business_unit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="The selected provider key could not be decrypted.") from exc
    return {
        "status": "success",
        "message": "The active provider has been copied as the default for business units without their own override.",
        "provider": result["provider"],
        "llm_model": result["llm_model"],
        "is_configured": result["is_configured"],
        "is_active": result["is_active"],
    }


@router.post("/admin/llm-config/use-global-default")
async def activate_global_default(business_unit: str = Query(min_length=1, max_length=100)):
    selected_business_unit = normalize_provider_scope(business_unit)
    if selected_business_unit == DEFAULT_PROVIDER_SCOPE:
        raise HTTPException(status_code=400, detail="The shared default scope is already the default.")
    try:
        result = use_global_default_for_business_unit(selected_business_unit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="The shared provider key could not be decrypted.") from exc
    return {
        "status": "success",
        "message": "The business unit now inherits the shared Admin default. Its saved override keys were retained but deactivated.",
        **result,
    }


@router.post("/admin/llm-config/use-gcp-default")
async def activate_gcp_default(
    business_unit: str = Query(min_length=1, max_length=100),
):
    selected_business_unit = normalize_provider_scope(business_unit)
    if selected_business_unit == DEFAULT_PROVIDER_SCOPE:
        raise HTTPException(status_code=400, detail='The GCP default can only be activated for a specific business unit.')
    try:
        result = use_gcp_default_for_business_unit(selected_business_unit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Could not activate the Cloud Run Gemini default.") from exc
    return {
        "status": "success",
        "message": "Cloud Run Gemini default activated. Saved provider keys were kept but set inactive.",
        **result,
    }


def _test_dynamic_llm_connection(provider: str, model_name: str, api_key: str) -> None:
    if provider.strip().lower() == "nvidia":
        output = invoke_nvidia_chat_completion(
            model_name,
            api_key,
            "Connection test. Reply with exactly the uppercase token OK and no other text.",
            max_tokens=64,
        ).strip()
        if output.upper() != "OK":
            raise ValueError(
                "The NVIDIA model responded, but the plain chat-completion check did not return OK."
            )
        return

    create_chat_model(provider, model_name, api_key).invoke(
        "Connection test. Respond exactly with the word: OK"
    )


@router.post("/admin/llm-config/test")
async def test_llm_connection(req: LLMConfigRequest):
    key = req.api_key.strip() if req.api_key and req.api_key.strip() else ""
    model = req.llm_model.strip()
    if not key:
        business_unit = normalize_provider_scope(req.business_unit)
        effective = get_llm_config(business_unit)
        if effective.get("provider") == req.provider and effective.get("api_key"):
            key = effective.get("api_key", "")
            model = model or effective.get("llm_model", "")
        else:
            try:
                config = get_business_unit_provider_config(business_unit, req.provider)
            except RuntimeError as exc:
                raise HTTPException(
                    status_code=503,
                    detail="Stored provider configuration could not be decrypted.",
                ) from exc
            key = config.get("api_key", "")
            model = model or config.get("llm_model", "")

    if not key:
        raise HTTPException(status_code=400, detail="Enter or configure an API key before testing.")
    if not model:
        raise HTTPException(status_code=400, detail="A provider model is required for testing.")

    try:
        _test_dynamic_llm_connection(req.provider, model, key)
    except Exception as exc:
        safe_detail = sanitize_provider_error(exc, key)
        raise HTTPException(
            status_code=400,
            detail=f"Connection failed for {req.provider} model '{model}': {safe_detail}",
        ) from exc
    return {"status": "success", "message": f"Successfully connected to {model}."}



@router.delete("/admin/users/{user_id}")
async def permanently_delete_managed_user(
    user_id: int,
    current_user: UserModel = Depends(require_owner_user),
    db: Session = Depends(get_db),
):
    """Permanently remove an account while preserving document and audit history."""
    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.email.strip().casefold() == current_user.email.strip().casefold():
        raise HTTPException(status_code=409, detail="The account owner cannot delete their own account.")
    if is_owner_admin_email(user.email):
        raise HTTPException(status_code=403, detail="The designated owner account is protected.")

    original_email = user.email
    try:
        # Keep review history queryable: transfer the FK to the owner and retain
        # the original actor explicitly in the immutable audit note.
        audit_rows = db.query(AuditLogModel).filter(
            AuditLogModel.user_email == original_email
        ).all()
        for audit in audit_rows:
            original_note = (audit.notes or "").strip()
            audit.notes = f"[Original actor account deleted: {original_email}] {original_note}".strip()
            audit.user_email = current_user.email
        db.query(ClauseModel).filter(ClauseModel.edited_by == user_id).update(
            {ClauseModel.edited_by: None}, synchronize_session=False
        )
        db.query(UserModel).filter(UserModel.id == user_id).update(
            {UserModel.is_active: False}, synchronize_session=False
        )
        db.delete(user)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail="Account deletion failed; no changes were committed.") from exc

    return {
        "status": "success",
        "deleted_user_id": user_id,
        "deleted_email": original_email,
        "preserved_audit_records": len(audit_rows),
        "message": "Account and login sessions permanently deleted. Documents remain available; uploader references are detached.",
    }


@router.delete("/admin/documents/{job_id}")
async def permanently_delete_document(
    job_id: str,
    current_user: UserModel = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    """Remove a document and all analysis records; fail closed if vector cleanup fails."""
    doc = db.query(DocumentModel).filter(DocumentModel.job_id == job_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    try:
        # Document-level vector storage is currently a no-op, but this cleanup
        # is ready for any points carrying the job_id payload in this collection.
        from backend.services.rag_service import RAGKnowledgeService
        rag = RAGKnowledgeService()
        rag.delete_document_knowledge(job_id)

        # Original uploads are processed from a temporary file and are not
        # persisted. Remove only generated reports whose names are scoped to
        # this exact job identifier.
        reports_dir = Path("backend/storage/reports").resolve()
        if reports_dir.exists():
            for candidate in reports_dir.glob(f"{job_id}*"):
                resolved = candidate.resolve()
                if reports_dir in resolved.parents and resolved.is_file():
                    resolved.unlink()

        db.query(PipelineEventModel).filter(PipelineEventModel.job_id == job_id).delete(synchronize_session=False)
        db.query(DocumentPageModel).filter(DocumentPageModel.job_id == job_id).delete(synchronize_session=False)
        db.query(ClauseModel).filter(ClauseModel.job_id == job_id).delete(synchronize_session=False)
        db.query(AuditLogModel).filter(AuditLogModel.job_id == job_id).delete(synchronize_session=False)
        db.delete(doc)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Document deletion could not be completed safely. No database changes were committed.",
        ) from exc

    return {
        "status": "success",
        "job_id": job_id,
        "message": "Document, extracted pages, clauses, pipeline events, audit entries and generated reports were deleted.",
    }


@router.get("/admin/activity")
async def get_admin_activity(
    action: Optional[str] = Query(default=None, max_length=40),
    actor: Optional[str] = Query(default=None, max_length=320),
    job_id: Optional[str] = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: UserModel = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    audit_query = db.query(AuditLogModel, DocumentModel.filename).outerjoin(
        DocumentModel, AuditLogModel.job_id == DocumentModel.job_id
    )
    pipeline_query = db.query(PipelineEventModel, DocumentModel.filename).outerjoin(
        DocumentModel, PipelineEventModel.job_id == DocumentModel.job_id
    )
    if job_id:
        audit_query = audit_query.filter(AuditLogModel.job_id == job_id.strip())
        pipeline_query = pipeline_query.filter(PipelineEventModel.job_id == job_id.strip())

    entries = []
    for audit, filename in audit_query.order_by(AuditLogModel.timestamp.desc()).limit(500).all():
        timestamp = audit.timestamp
        if timestamp and timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        entries.append({
            "id": f"audit-{audit.id}",
            "job_id": audit.job_id,
            "file_name": filename or "Deleted document",
            "actor": audit.user_email,
            "action": audit.action,
            "notes": audit.notes or audit.reviewer_comment or "",
            "escalated": bool(audit.escalation_status),
            "event_type": "review",
            "timestamp": timestamp.isoformat() if timestamp else None,
            "_sort": timestamp.timestamp() if timestamp else 0,
        })

    for event, filename in pipeline_query.order_by(PipelineEventModel.created_at.desc()).limit(500).all():
        timestamp = event.created_at
        if timestamp and timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        entries.append({
            "id": f"pipeline-{event.id}",
            "job_id": event.job_id,
            "file_name": filename or "Deleted document",
            "actor": "System / Document pipeline",
            "action": event.step or "PIPELINE",
            "notes": event.message or "",
            "escalated": False,
            "event_type": "pipeline",
            "timestamp": timestamp.isoformat() if timestamp else None,
            "_sort": timestamp.timestamp() if timestamp else 0,
        })

    if action:
        action_filter = action.strip().casefold()
        entries = [item for item in entries if action_filter in item["action"].casefold()]
    if actor:
        actor_filter = actor.strip().casefold()
        entries = [item for item in entries if actor_filter in item["actor"].casefold()]
    entries.sort(key=lambda item: item["_sort"], reverse=True)
    for item in entries:
        item.pop("_sort", None)

    return {"activities": entries[:limit]}


@router.get("/admin/users")
async def list_managed_users(
    current_user: UserModel = Depends(require_owner_user),
    db: Session = Depends(get_db),
):
    users = db.query(UserModel).order_by(UserModel.created_at.desc()).all()
    return {
        "users": [{
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "business_unit": user.business_unit,
            "role": user.role,
            "approval_status": user.approval_status,
            "is_active": user.is_active,
            "created_at": user.created_at,
        } for user in users]
    }


@router.post("/admin/users/{user_id}/status")
async def set_managed_user_status(
    user_id: int,
    request: UserStatusRequest,
    current_user: UserModel = Depends(require_owner_user),
    db: Session = Depends(get_db),
):
    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.email.strip().casefold() == current_user.email.strip().casefold():
        raise HTTPException(status_code=409, detail="The account owner cannot disable their own account.")
    user.is_active = request.is_active
    db.commit()
    return {
        "status": "success",
        "user_id": user.id,
        "is_active": user.is_active,
        "message": "Account enabled." if user.is_active else "Account disabled; future API requests are revoked.",
    }
