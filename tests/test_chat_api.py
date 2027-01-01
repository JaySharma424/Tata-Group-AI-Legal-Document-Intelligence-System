import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api.v1 import chat


class FakeQuery:
    def __init__(self, first_value=None):
        self.first_value = first_value

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self.first_value

    def limit(self, *args, **kwargs):
        return self

    def all(self):
        return []


class FakeDB:
    def __init__(self, document=None):
        self.document = document

    def query(self, model):
        return FakeQuery(self.document)


def test_nvidia_chat_uses_direct_completion_and_returns_policy_references(monkeypatch):
    calls = {}
    monkeypatch.setattr(
        chat,
        "get_llm_config",
        lambda business_unit: {
            "provider": "nvidia",
            "llm_model": "nvidia/nemotron-3.5-lightning-30b-a3b",
            "api_key": "test-key",
        },
    )
    monkeypatch.setattr(
        chat.rag_service,
        "semantic_search",
        lambda query, top_k: [{"ref": "POL-001", "text": "Approved policy excerpt"}],
    )

    def fake_completion(model, api_key, prompt, *, max_tokens, timeout_seconds):
        calls.update(
            model=model,
            api_key=api_key,
            prompt=prompt,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
        )
        return "Review the clause against POL-001."

    monkeypatch.setattr(chat, "invoke_nvidia_chat_completion", fake_completion)
    monkeypatch.setattr(chat, "check_is_admin", lambda user: False)

    user = SimpleNamespace(business_unit="Legal", role="Legal Analyst")
    payload = chat.ChatRequest(query="What policy applies to confidentiality?")
    result = asyncio.run(
        chat.chat_with_legal_rag(payload, current_user=user, db=FakeDB())
    )

    assert result["answer"] == "Review the clause against POL-001."
    assert result["references"][0]["ref"] == "POL-001"
    assert calls["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert calls["api_key"] == "test-key"
    assert calls["max_tokens"] == 4096
    assert "Approved policy context" in calls["prompt"]


def test_chat_rejects_document_from_another_business_unit(monkeypatch):
    document = SimpleNamespace(
        job_id="foreign-job",
        business_unit="Procurement",
        filename="procurement.pdf",
        review_status="PENDING_REVIEW",
    )
    monkeypatch.setattr(
        chat,
        "get_llm_config",
        lambda business_unit: {
            "provider": "gemini",
            "llm_model": "gemini-3.8-flash",
            "api_key": "test-key",
        },
    )
    monkeypatch.setattr(chat, "check_is_admin", lambda user: False)

    user = SimpleNamespace(business_unit="Enterprise Legal", role="Legal Analyst")
    payload = chat.ChatRequest(query="Summarize this document", document_id="foreign-job")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            chat.chat_with_legal_rag(
                payload,
                current_user=user,
                db=FakeDB(document=document),
            )
        )

    assert exc.value.status_code == 403
