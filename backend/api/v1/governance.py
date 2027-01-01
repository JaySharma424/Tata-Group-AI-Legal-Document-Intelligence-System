import os
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import AuditLogModel, DocumentModel, UserModel
from backend.api.v1.auth import get_current_user
from backend.api.v1.admin_auth import check_is_admin

router = APIRouter()

class ReviewActionEnum(str, Enum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    ESCALATE = "ESCALATE"
    EDIT = "EDIT"

class GovernanceReviewRequest(BaseModel):
    job_id: str = Field(..., description="Target document or job identifier")
    action: ReviewActionEnum = Field(..., description="Governance action taken")
    notes: Optional[str] = Field(default="", description="Reviewer feedback or notes")

@router.post("/review", status_code=status.HTTP_201_CREATED)
async def submit_review(
    payload: GovernanceReviewRequest, 
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    doc = db.query(DocumentModel).filter(DocumentModel.job_id == payload.job_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    if (
        not check_is_admin(current_user)
        and (doc.business_unit or "").strip().casefold()
        != (current_user.business_unit or "").strip().casefold()
    ):
        raise HTTPException(status_code=403, detail="This document belongs to another business unit.")

    action_value = payload.action.value.upper()
    if (doc.review_status or "").startswith("ADMIN_") and not check_is_admin(current_user):
        raise HTTPException(
            status_code=409,
            detail="An administrator has already decided on this document.",
        )

    reviewer_roles = {
        "Admin", "General Counsel", "Senior Reviewer",
        "Compliance Officer", "Procurement Specialist", "Legal Analyst",
    }
    if action_value in {"APPROVED", "REJECTED"} and not check_is_admin(current_user):
        if current_user.role not in reviewer_roles:
            raise HTTPException(
                status_code=403,
                detail="Your role is not authorized to finalize this document review.",
            )

    if action_value == "APPROVED":
        doc.review_status = "ACCEPT"
    elif action_value == "REJECTED":
        doc.review_status = "REJECT"
    elif action_value == "ESCALATE":
        doc.review_status = "ESCALATE"
        doc.requires_manual_review = True
        doc.review_priority = "HIGH"

    db_audit = AuditLogModel(
        job_id=payload.job_id,
        user_email=current_user.email,
        action=action_value,
        notes=payload.notes,
        reviewer_comment=payload.notes,
        escalation_status=(action_value == "ESCALATE"),
        timestamp=datetime.now(timezone.utc)
    )
    db.add(db_audit)
    db.commit()

    return {
        "status": "success",
        "job_id": payload.job_id,
        "action": action_value,
        "message": f"Review action '{action_value}' recorded successfully."
    }