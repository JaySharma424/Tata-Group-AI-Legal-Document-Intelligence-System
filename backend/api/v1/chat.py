import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.api.v1.admin_auth import check_is_admin
from backend.api.v1.auth import get_current_user
from backend.database import get_db
from backend.models import ClauseModel, DocumentModel, UserModel
from backend.services.llm_config import create_chat_model, get_llm_config
from backend.services.rag_service import RAGKnowledgeService

router = APIRouter()
rag_service = RAGKnowledgeService()


class ChatMessage(BaseModel):
    role: Optional[str] = "user"
    text: Optional[str] = ""


class ChatRequest(BaseModel):
    query: str
    user_id: Optional[str] = "default_user"
    document_id: Optional[str] = None
    chat_history: Optional[List[ChatMessage]] = []


@router.post("/query")
async def chat_with_legal_rag(
    payload: ChatRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user_query = payload.query.strip()
    if not user_query:
        raise HTTPException(status_code=422, detail="A legal question is required.")

    config = get_llm_config(current_user.business_unit)
    provider = config.get("provider", "")
    model = config.get("llm_model", "")
    api_key = config.get("api_key", "")
    if not provider or not model or not api_key:
        raise HTTPException(
            status_code=503,
            detail=f"No active AI provider is configured for {current_user.business_unit}.",
        )

    if payload.document_id:
        doc = db.query(DocumentModel).filter(DocumentModel.job_id == payload.document_id).first()
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found.")
        if (
            not check_is_admin(current_user)
            and doc.business_unit.strip().casefold() != current_user.business_unit.strip().casefold()
        ):
            raise HTTPException(status_code=403, detail="This document belongs to another business unit.")
    else:
        documents = db.query(DocumentModel)
        if not check_is_admin(current_user):
            documents = documents.filter(DocumentModel.business_unit == current_user.business_unit)
        doc = documents.order_by(DocumentModel.created_at.desc()).first()

    clauses = (
        db.query(ClauseModel).filter(ClauseModel.job_id == doc.job_id).all()
        if doc else []
    )
    document_context = "No document currently loaded in this business-unit workspace."
    if doc:
        document_context = (
            f"Filename: {doc.filename}\n"
            f"Business Unit: {doc.business_unit}\n"
        )
    if clauses:
        document_context += "\nExtracted clauses:\n" + "\n".join(
            f"[{index}] {clause.clause_type} (Risk: {clause.risk_level})\n"
            f"Text: {clause.extracted_text}\nRationale: {clause.risk_rationale}"
            for index, clause in enumerate(clauses, start=1)
        )

    references = rag_service.semantic_search(user_query, top_k=5)
    policy_context = "\n".join(
        f"- [{item.get('ref', 'REF')}]: {item.get('text', '')}"
        for item in references
    ) or "No specific corporate policies matched."
    history = "\n".join(
        f"{(message.role or 'user').capitalize()}: {message.text or ''}"
        for message in (payload.chat_history or [])[-5:]
    ) or "No previous context."

    prompt = f"""
You are Aadhya, Tata Group's legal intelligence assistant. Answer legal,
contract, risk, and corporate policy questions professionally. Decline
unrelated requests briefly.

Business unit: {current_user.business_unit}
Recent conversation:
{history}

Document context:
{document_context}

Approved policy context:
{policy_context}

User question: {user_query}
"""
    try:
        response = create_chat_model(provider, model, api_key).invoke(prompt)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail="The configured AI provider could not complete the request.",
        ) from exc

    answer = response.content
    if not isinstance(answer, str):
        answer = json.dumps(answer)
    if not answer.strip():
        raise HTTPException(status_code=502, detail="The configured AI provider returned an empty response.")
    return {"answer": answer, "references": references}
