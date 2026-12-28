from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.v1.admin_auth import check_is_admin, is_owner_admin_email
from backend.api.v1.auth import get_current_user, normalize_business_unit
from backend.database import get_db
from backend.models import UserModel
from backend.services.llm_config import (
    create_chat_model,
    get_business_unit_llm_configs,
    get_business_unit_provider_config,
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


class LLMConfigRequest(BaseModel):
    business_unit: str = Field(min_length=1, max_length=100)
    provider: Literal["nvidia", "gemini", "openai", "claude"]
    api_key: Optional[str] = Field(default=None, max_length=500)
    llm_model: str = Field(min_length=1, max_length=200)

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
    user.role = request.role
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
    user.role = request.role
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


@router.get("/admin/llm-config")
async def get_config(business_unit: str = Query(min_length=1, max_length=100)):
    selected_business_unit = normalize_business_unit(business_unit, allow_unknown=True)
    providers = get_business_unit_llm_configs(selected_business_unit)
    active_provider = next((item for item in providers if item["is_active"]), None)
    return {
        "status": "success",
        "business_unit": selected_business_unit,
        "provider": active_provider["provider"] if active_provider else "",
        "llm_model": active_provider["llm_model"] if active_provider else "",
        "is_configured": bool(active_provider and active_provider["is_configured"]),
        "providers": providers,
    }


@router.post("/admin/llm-config")
async def update_config(req: LLMConfigRequest):
    try:
        updated = update_business_unit_llm_config(
            business_unit=normalize_business_unit(req.business_unit, allow_unknown=True),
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


def _test_dynamic_llm_connection(provider: str, model_name: str, api_key: str) -> None:
    create_chat_model(provider, model_name, api_key).invoke(
        "Connection test. Respond exactly with the word: OK"
    )


@router.post("/admin/llm-config/test")
async def test_llm_connection(req: LLMConfigRequest):
    key = req.api_key.strip() if req.api_key and req.api_key.strip() else ""
    model = req.llm_model.strip()
    if not key:
        try:
            config = get_business_unit_provider_config(
                normalize_business_unit(req.business_unit, allow_unknown=True),
                req.provider,
            )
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
        raise HTTPException(
            status_code=400,
            detail=f"Connection failed for the selected {req.provider} model. Verify the key and model.",
        ) from exc
    return {"status": "success", "message": f"Successfully connected to {model}."}
