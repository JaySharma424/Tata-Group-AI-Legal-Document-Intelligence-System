from types import SimpleNamespace
import asyncio
import io
import json
import sys

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.v1 import admin_routes
from backend.api.v1 import auth
from backend.api.v1 import chat
from backend.api.v1 import governance
from backend.api.v1 import documents as documents_api
from backend.api.v1.admin_auth import (
    OWNER_ADMIN_EMAIL,
    check_is_admin,
    is_owner_admin_email,
    resolve_user_role,
)
from backend.api.v1.documents import _get_accessible_document
from backend.api.v1 import review
from backend.document_pipeline.clause_extraction.reasoning_service import (
    LegalReasoningService,
    LLMProviderInvocationError,
    LLMStructuredOutputError,
    sanitize_provider_error,
)
from backend.document_pipeline.workers.document_worker import (
    _evaluate_clauses_operation,
    _flag_failed_analysis_for_manual_review,
)
from backend.document_pipeline.workers.document_worker import _persist_results_operation
from backend.models import AuditLogModel, BusinessUnitLLMConfigModel, ClauseModel, DocumentModel, PipelineEventModel
from backend.services import llm_config


def test_display_name_or_email_substring_does_not_grant_admin_access():
    user = SimpleNamespace(
        email="alex.admin@example.com",
        full_name="Alex Admin",
        role="Compliance Officer",
    )

    assert not check_is_admin(user)
    with pytest.raises(HTTPException) as error:
        admin_routes.require_admin_user(user)
    assert error.value.status_code == 403


def test_authorized_admin_role_can_access_admin_routes():
    user = SimpleNamespace(
        email="reviewer@example.com",
        full_name="Legal Reviewer",
        role="Admin",
    )

    assert admin_routes.require_admin_user(user) is user


def test_owner_can_approve_allowlisted_email_as_a_normal_user(monkeypatch):
    user = SimpleNamespace(
        id=42,
        email="admin@tata.com",
        full_name="Approved User",
        role="Compliance Officer",
        approval_status="APPROVED",
        approved_by=OWNER_ADMIN_EMAIL,
        is_active=True,
        business_unit="Legal",
        last_login=None,
        password="hashed-test-password",
    )

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return user

    class Database:
        def query(self, *_models):
            return Query()

        def commit(self):
            pass

        def refresh(self, _user):
            pass

    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setattr(
        auth.id_token,
        "verify_oauth2_token",
        lambda *_args, **_kwargs: {
            "email": "legal.admin@tata.com",
            "email_verified": True,
            "name": "Approved User",
        },
    )
    monkeypatch.setattr(auth, "create_access_token", lambda *_args, **_kwargs: "access-token")

    response = asyncio.run(auth.google_login(
        auth.GoogleLoginRequest(credential="verified-google-credential"),
        db=Database(),
    ))

    assert response["user"]["id"] == user.id
    assert response["user"]["role"] == "Compliance Officer"
    assert not check_is_admin(user)


def test_admin_roles_are_assigned_only_to_exact_allowlisted_emails():
    assert resolve_user_role("admin@tata.com", "Compliance Officer") == "Compliance Officer"
    assert resolve_user_role(
        "legal.admin@tata.com",
        "Compliance Officer",
        email_verified=True,
    ) == "Admin"
    assert resolve_user_role("alex.admin@example.com", "Admin") == "Compliance Officer"
    assert resolve_user_role(
        "reviewer@example.com",
        "Senior Reviewer",
        email_verified=True,
    ) == "Senior Reviewer"
    assert is_owner_admin_email(OWNER_ADMIN_EMAIL.upper())
    assert resolve_user_role(
        OWNER_ADMIN_EMAIL,
        "Compliance Officer",
        email_verified=True,
    ) == "Admin"


def test_only_the_designated_owner_can_approve_accounts():
    owner = SimpleNamespace(email=OWNER_ADMIN_EMAIL, role="Admin")
    other_admin = SimpleNamespace(email="legal.admin@tata.com", role="Admin")

    assert admin_routes.require_owner_user(owner) is owner
    with pytest.raises(HTTPException) as error:
        admin_routes.require_owner_user(other_admin)
    assert error.value.status_code == 403


def test_allowlisted_admin_cannot_register_with_an_unverified_email():
    request = auth.UserRegister(
        email="legal.admin@tata.com",
        password="test-password",
        full_name="Admin",
        business_unit="Enterprise Legal",
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(auth.register(request, db=None))

    assert error.value.status_code == 403


def test_allowlisted_admin_token_requires_google_authentication(monkeypatch):
    monkeypatch.setattr(
        auth.jwt,
        "decode",
        lambda *_args, **_kwargs: {"sub": "legal.admin@tata.com"},
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(auth.get_current_user("unsigned-provider-token", db=None))

    assert error.value.status_code == 401


def test_password_login_rejects_a_mismatched_business_unit(monkeypatch):
    user = SimpleNamespace(
        email="analyst@example.com",
        password="hashed-password",
        business_unit="Legal",
        role="Compliance Officer",
        is_active=True,
    )

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return user

    class Database:
        def query(self, *_models):
            return Query()

    monkeypatch.setattr(auth, "verify_password", lambda *_args: True)

    with pytest.raises(HTTPException) as error:
        asyncio.run(auth.login(
            user_credentials=SimpleNamespace(username=user.email, password="password"),
            business_unit="Procurement",
            db=Database(),
        ))

    assert error.value.status_code == 403


def test_password_login_rejects_pending_registration(monkeypatch):
    user = SimpleNamespace(
        email="pending@example.com",
        password="hashed-password",
        business_unit="Legal",
        role="Compliance Officer",
        is_active=True,
        approval_status="PENDING",
    )

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return user

    class Database:
        def query(self, *_models):
            return Query()

    monkeypatch.setattr(auth, "verify_password", lambda *_args: True)

    with pytest.raises(HTTPException) as error:
        asyncio.run(auth.login(
            user_credentials=SimpleNamespace(username=user.email, password="password"),
            business_unit="Legal",
            db=Database(),
        ))

    assert error.value.status_code == 403
    assert OWNER_ADMIN_EMAIL in error.value.detail


def test_verified_google_admin_login_sets_admin_role_and_token_provider(monkeypatch):
    token_data = {}

    class Query:
        def filter(self, *_args):
            return self

        def first(self):
            return None

    class Database:
        def query(self, *_args):
            return Query()

        def add(self, user):
            self.user = user

        def commit(self):
            pass

        def refresh(self, _user):
            pass

    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setattr(
        auth.id_token,
        "verify_oauth2_token",
        lambda *_args, **_kwargs: {
            "email": OWNER_ADMIN_EMAIL,
            "email_verified": True,
            "name": "Admin",
        },
    )
    monkeypatch.setattr(auth, "get_password_hash", lambda _password: "hashed-password")
    monkeypatch.setattr(
        auth,
        "create_access_token",
        lambda data, **_kwargs: (token_data.update(data) or "access-token"),
    )

    db = Database()
    response = asyncio.run(
        auth.google_login(
            auth.GoogleLoginRequest(credential="verified-google-credential"),
            db=db,
        )
    )

    assert response["user"]["role"] == "Admin"
    assert db.user.approval_status == "APPROVED"
    assert db.user.is_active is True
    assert token_data["auth_provider"] == "google"


def test_registration_creates_pending_account_without_login_token(monkeypatch):
    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return None

    class Database:
        def query(self, *_models):
            return Query()

        def add(self, user):
            self.user = user

        def commit(self):
            pass

    monkeypatch.setattr(auth, "get_password_hash", lambda _password: "hashed-password")
    db = Database()
    result = asyncio.run(auth.register(
        auth.UserRegister(
            email="new.user@example.com",
            password="secure-password",
            full_name="New User",
            business_unit="Legal",
            role="Admin",
        ),
        db=db,
    ))

    assert result["status"] == "pending"
    assert "access_token" not in result
    assert db.user.approval_status == "PENDING"
    assert db.user.role == "Compliance Officer"


def test_owner_approval_assigns_role_and_records_approver():
    pending_user = SimpleNamespace(
        id=42,
        email="new.user@example.com",
        full_name="New User",
        business_unit="Legal",
        approval_status="PENDING",
        role="Compliance Officer",
        approved_by=None,
        approved_at=None,
    )

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return pending_user

    class Database:
        def query(self, *_models):
            return Query()

        def commit(self):
            pass

        def refresh(self, _user):
            pass

    result = asyncio.run(admin_routes.approve_pending_user(
        42,
        admin_routes.UserApprovalRequest(role="Admin"),
        SimpleNamespace(email=OWNER_ADMIN_EMAIL, role="Admin"),
        Database(),
    ))

    assert result["status"] == "approved"
    assert pending_user.approval_status == "APPROVED"
    assert pending_user.role == "Admin"
    assert pending_user.approved_by == OWNER_ADMIN_EMAIL


def test_llm_config_never_returns_key_material(monkeypatch):
    secret = "sensitive-provider-key"
    monkeypatch.setattr(
        admin_routes,
        "get_business_unit_llm_configs",
        lambda _business_unit: [{
            "provider": "gemini",
            "llm_model": "gemini-test",
            "is_configured": True,
            "is_active": True,
        }],
    )
    monkeypatch.setattr(admin_routes, "get_llm_config", lambda _business_unit: {
        "provider": "gemini",
        "llm_model": "gemini-test",
        "is_configured": True,
        "config_source": "admin_override",
    })
    monkeypatch.setattr(admin_routes, "get_gcp_default_llm_config", lambda: {
        "provider": "gemini",
        "llm_model": "gemini-default-test",
        "api_key": "",
        "is_configured": False,
    })
    monkeypatch.setattr(
        admin_routes,
        "update_business_unit_llm_config",
        lambda **_: {
            "business_unit": "Enterprise Legal",
            "provider": "gemini",
            "llm_model": "gemini-test",
            "is_configured": True,
            "is_active": True,
        },
    )

    get_result = asyncio.run(admin_routes.get_config("Enterprise Legal"))
    post_result = asyncio.run(admin_routes.update_config(admin_routes.LLMConfigRequest(
        business_unit="Enterprise Legal",
        provider="gemini",
        api_key=secret,
        llm_model="gemini-test",
    )))

    assert get_result["is_configured"] is True
    assert get_result["providers"][0]["provider"] == "gemini"
    assert secret not in str(get_result)
    assert secret not in str(post_result)


def test_provider_keys_are_encrypted_before_storage(monkeypatch):
    secret = "provider-key-that-must-not-be-plaintext"
    monkeypatch.setenv("LLM_CONFIG_ENCRYPTION_KEY", "dedicated-test-encryption-secret")

    encrypted = llm_config.encrypt_api_key(secret)

    assert secret not in encrypted
    assert llm_config.decrypt_api_key(encrypted) == secret


def test_business_unit_config_does_not_fall_back_to_global_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    class Query:
        def filter(self, *_conditions):
            return self

        def order_by(self, *_columns):
            return self

        def first(self):
            return None

        def all(self):
            return []

    class Database:
        def query(self, *_models):
            return Query()

        def close(self):
            pass

    monkeypatch.setattr(llm_config, "ensure_business_unit_llm_config_table", lambda: None)
    monkeypatch.setattr(llm_config, "SessionLocal", Database)
    monkeypatch.setattr(
        llm_config,
        "SystemConfigModel",
        type("LegacyConfig", (), {"api_key": "global-key", "llm_model": "old-model"}),
    )

    result = llm_config.get_llm_config("Procurement")

    assert result["api_key"] == ""
    assert result["is_configured"] is False


def test_provider_configs_are_encrypted_and_isolated_by_business_unit(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    BusinessUnitLLMConfigModel.__table__.create(bind=engine, checkfirst=True)
    monkeypatch.setattr(llm_config, "engine", engine)
    monkeypatch.setattr(llm_config, "SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setenv("LLM_CONFIG_ENCRYPTION_KEY", "unit-test-encryption-secret")
    try:
        llm_config.update_business_unit_llm_config(
            "Legal",
            "claude",
            "claude-test",
            "claude-provider-secret",
        )
        llm_config.update_business_unit_llm_config(
            "Procurement",
            "openai",
            "gpt-test",
            "openai-provider-secret",
        )

        legal = llm_config.get_llm_config("Legal")
        procurement = llm_config.get_llm_config("Procurement")

        assert (legal["provider"], legal["api_key"]) == ("claude", "claude-provider-secret")
        assert (procurement["provider"], procurement["api_key"]) == ("openai", "openai-provider-secret")
        with llm_config.SessionLocal() as db:
            stored = db.query(BusinessUnitLLMConfigModel).all()
            assert all(row.api_key_encrypted not in {"claude-provider-secret", "openai-provider-secret"} for row in stored)
    finally:
        engine.dispose()


def test_reasoning_does_not_report_success_when_provider_fails(monkeypatch):
    monkeypatch.setattr(
        "backend.document_pipeline.clause_extraction.reasoning_service.get_llm_config",
        lambda _business_unit: {
            "provider": "openai",
            "llm_model": "gpt-test",
            "api_key": "test-key",
        },
    )
    monkeypatch.setattr(
        "backend.document_pipeline.clause_extraction.reasoning_service.create_chat_model",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("provider unavailable")),
    )

    with pytest.raises(LLMProviderInvocationError, match="openai model.*provider unavailable"):
        LegalReasoningService().evaluate_risk_and_reasoning(
            [{"clause_type": "Liability", "extracted_text": "Sample clause"}],
            business_unit="Legal",
        )


def test_document_access_is_scoped_to_the_authenticated_business_unit():
    document = SimpleNamespace(business_unit="Procurement")

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return document

    class Database:
        def query(self, *_models):
            return Query()

    user = SimpleNamespace(
        email="analyst@example.com",
        business_unit="Legal",
        role="Compliance Officer",
    )

    with pytest.raises(HTTPException) as error:
        _get_accessible_document(Database(), "job-1", user)

    assert error.value.status_code == 403


def test_chat_rejects_documents_from_other_business_units(monkeypatch):
    document = SimpleNamespace(job_id="job-1", business_unit="Procurement")

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return document

    class Database:
        def query(self, *_models):
            return Query()

    monkeypatch.setattr(chat, "get_llm_config", lambda _business_unit: {
        "provider": "gemini",
        "llm_model": "gemini-test",
        "api_key": "test-key",
    })
    user = SimpleNamespace(
        email="analyst@example.com",
        business_unit="Legal",
        role="Compliance Officer",
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(chat.chat_with_legal_rag(
            chat.ChatRequest(query="Summarize this document", document_id="job-1"),
            user,
            Database(),
        ))

    assert error.value.status_code == 403


def test_admin_document_directory_includes_pipeline_and_review_status():
    document = SimpleNamespace(
        job_id="job-1",
        id=1,
        review_status="PENDING_REVIEW",
        uploaded_by="user@example.com",
        filename="contract.pdf",
        business_unit="Procurement",
        document_category="Vendor Agreement",
        document_type="MSA",
        confidentiality_level="Confidential",
        review_priority="High",
        requires_manual_review=False,
        created_at=None,
        ocr_confidence=0,
        pages=1,
    )
    event = SimpleNamespace(
        step="FAILED",
        progress=100,
        message="Document processing failed.",
    )

    class Query:
        def __init__(self, rows=None):
            self.rows = rows or []

        def filter(self, *_conditions):
            return self

        def order_by(self, *_columns):
            return self

        def all(self):
            return self.rows

        def first(self):
            return self.rows[0] if self.rows else None

        def count(self):
            return len(self.rows)

    class Database:
        def query(self, model):
            if model is DocumentModel:
                return Query([document])
            if model is PipelineEventModel:
                return Query([event])
            return Query()

    result = asyncio.run(review.get_admin_all_documents(
        SimpleNamespace(email="admin@example.com", role="Admin"),
        Database(),
    ))

    assert result["total_documents"] == 1
    assert result["documents"][0]["processing_status"] == "FAILED"
    assert result["documents"][0]["status"] == "PENDING_REVIEW"


def test_owner_email_always_has_admin_privileges_even_with_stale_role():
    owner = SimpleNamespace(email=OWNER_ADMIN_EMAIL, role="Compliance Officer")
    assert check_is_admin(owner)
    assert admin_routes.require_admin_user(owner) is owner


def test_owner_rejection_deletes_only_pending_registration():
    pending_user = SimpleNamespace(
        id=91,
        email="reject.me@example.com",
        approval_status="PENDING",
    )

    class Query:
        def filter(self, *_conditions):
            return self
        def first(self):
            return pending_user

    class Database:
        deleted = None
        committed = False
        def query(self, *_models):
            return Query()
        def delete(self, user):
            self.deleted = user
        def commit(self):
            self.committed = True

    db = Database()
    result = asyncio.run(admin_routes.reject_pending_user(
        91,
        SimpleNamespace(email=OWNER_ADMIN_EMAIL, role="Admin"),
        db,
    ))
    assert result["status"] == "rejected"
    assert result["deleted_user"] == pending_user.email
    assert db.deleted is pending_user
    assert db.committed


def test_owner_account_cannot_be_rejected():
    owner = SimpleNamespace(id=1, email=OWNER_ADMIN_EMAIL, approval_status="PENDING")

    class Query:
        def filter(self, *_conditions):
            return self
        def first(self):
            return owner

    class Database:
        def query(self, *_models):
            return Query()

    with pytest.raises(HTTPException) as error:
        asyncio.run(admin_routes.reject_pending_user(
            1,
            SimpleNamespace(email=OWNER_ADMIN_EMAIL, role="Admin"),
            Database(),
        ))
    assert error.value.status_code == 403

def test_new_business_unit_does_not_implicitly_call_gemini_38_fallback(monkeypatch):
    class Query:
        def filter(self, *_conditions):
            return self

        def order_by(self, *_columns):
            return self

        def first(self):
            return None

        def all(self):
            return []

    class Database:
        def query(self, *_models):
            return Query()

        def close(self):
            pass

    monkeypatch.setattr(llm_config, "ensure_business_unit_llm_config_table", lambda: None)
    monkeypatch.setattr(llm_config, "SessionLocal", Database)
    monkeypatch.setenv("GEMINI_API_KEY", "cloud-run-gemini-test-key")
    monkeypatch.delenv("GEMINI_LLM_MODEL", raising=False)

    result = llm_config.get_llm_config("Procurement")

    assert result["provider"] == ""
    assert result["llm_model"] == ""
    assert result["api_key"] == ""
    assert result["is_configured"] is False
    assert result["config_source"] == "unconfigured"


def test_admin_saved_nvidia_key_is_inherited_by_procurement_upload(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    BusinessUnitLLMConfigModel.__table__.create(bind=engine, checkfirst=True)
    monkeypatch.setattr(llm_config, "engine", engine)
    monkeypatch.setattr(
        llm_config,
        "SessionLocal",
        sessionmaker(bind=engine, autoflush=False),
    )
    monkeypatch.setenv("LLM_CONFIG_ENCRYPTION_KEY", "integration-admin-key-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-fallback-must-not-be-used")
    test_connection = {}
    reasoning_call = {}

    class FakeReasoningResponse:
        content = json.dumps([{
            "clause_type": "Liability",
            "extracted_text": "Unlimited liability exposure.",
            "confidence_score": 0.91,
            "risk_level": "HIGH",
            "risk_rationale": "POLICY-001 requires an approved liability cap.",
            "rag_reference_used": "POLICY-001",
            "page_reference": "1",
            "involved_party": "Supplier",
            "obligation_owner": "Legal",
            "recommended_action": "Amend clause",
            "proposed_redline": "Liability shall be capped at the agreed fees.",
        }])

    class FakeReasoningModel:
        def invoke(self, prompt):
            reasoning_call["prompt"] = prompt
            return SimpleNamespace(content=json.dumps({
                "analyses": json.loads(FakeReasoningResponse.content)
            }))

    def fake_create_chat_model(provider, model, api_key, **kwargs):
        reasoning_call.update({
            "provider": provider,
            "model": model,
            "api_key": api_key,
            **kwargs,
        })
        return FakeReasoningModel()

    monkeypatch.setattr(
        admin_routes,
        "_test_dynamic_llm_connection",
        lambda provider, model, key: test_connection.update({
            "provider": provider, "model": model, "api_key": key,
        }),
    )
    def fake_invoke_nvidia_chat_completion(model, api_key, prompt, *, max_tokens, timeout_seconds):
        reasoning_call.update({
            "provider": "nvidia",
            "model": model,
            "api_key": api_key,
            "prompt": prompt,
            "max_tokens": max_tokens,
            "timeout_seconds": timeout_seconds,
        })
        return json.dumps({"analyses": json.loads(FakeReasoningResponse.content)})

    monkeypatch.setattr(
        "backend.document_pipeline.clause_extraction.reasoning_service.invoke_nvidia_chat_completion",
        fake_invoke_nvidia_chat_completion,
    )

    api_key = "nvapi-integration-test-secret"
    request = admin_routes.LLMConfigRequest(
        business_unit="Enterprise Legal",
        provider="nvidia",
        llm_model="nvidia/nemotron-test",
        api_key=api_key,
    )
    connection_result = asyncio.run(admin_routes.test_llm_connection(request))
    save_result = asyncio.run(admin_routes.update_config(request))
    saved_key_test = asyncio.run(admin_routes.test_llm_connection(
        admin_routes.LLMConfigRequest(
            business_unit="Enterprise Legal",
            provider="nvidia",
            llm_model="nvidia/nemotron-test",
            api_key=None,
        )
    ))
    default_result = asyncio.run(admin_routes.set_global_default("Enterprise Legal"))

    assert connection_result["status"] == "success"
    assert saved_key_test["status"] == "success"
    assert test_connection["api_key"] == api_key
    assert test_connection == {
        "provider": "nvidia",
        "model": "nvidia/nemotron-test",
        "api_key": api_key,
    }
    assert save_result["status"] == "success"
    assert default_result["status"] == "success"

    # Simulate an old Procurement-specific Gemini override that was causing
    # new uploads in that unit to call the overloaded Gemini 3.8 model.
    llm_config.update_business_unit_llm_config(
        "Procurement",
        "gemini",
        "gemini-3.8-flash",
        "stale-procurement-gemini-key",
    )
    assert llm_config.get_llm_config("Procurement")["provider"] == "gemini"
    inherit_result = asyncio.run(admin_routes.activate_global_default("Procurement"))
    assert inherit_result["status"] == "success"
    with llm_config.SessionLocal() as db:
        procurement_gemini = db.query(BusinessUnitLLMConfigModel).filter(
            BusinessUnitLLMConfigModel.business_unit == "Procurement",
            BusinessUnitLLMConfigModel.provider == "gemini",
        ).one()
        assert procurement_gemini.is_active is False
        assert llm_config.decrypt_api_key(procurement_gemini.api_key_encrypted) == "stale-procurement-gemini-key"

    effective = llm_config.get_llm_config("Procurement")
    assert effective["provider"] == "nvidia"
    assert effective["llm_model"] == "nvidia/nemotron-test"
    assert effective["api_key"] == api_key
    assert effective["config_source"] == "global_default"

    evaluated = LegalReasoningService().evaluate_risk_and_reasoning(
        [{
            "clause_type": "Liability",
            "extracted_text": "Unlimited liability exposure.",
            "rag_reference_used": "POLICY-001",
            "matched_policy_text": "Liability shall be capped.",
            "taxonomy_risk": "HIGH",
            "page_reference": "1",
            "confidence_score": 0.91,
        }],
        business_unit="Procurement",
        user_role="Procurement Specialist",
    )
    assert evaluated[0]["risk_level"] == "HIGH"
    assert reasoning_call["provider"] == "nvidia"
    assert reasoning_call["model"] == "nvidia/nemotron-test"
    assert reasoning_call["api_key"] == api_key
    assert reasoning_call["max_tokens"] == 2048
    assert reasoning_call["timeout_seconds"] == 30
    assert "Return exactly one JSON object" in reasoning_call["prompt"]

    class BackgroundTasks:
        def __init__(self):
            self.tasks = []

        def add_task(self, function, *args):
            self.tasks.append((function, args))

    class Database:
        def __init__(self):
            self.document = None

        def add(self, document):
            self.document = document

        def commit(self):
            pass

    user = SimpleNamespace(
        email="procurement.user@example.com",
        role="Procurement Specialist",
        business_unit="Procurement",
    )
    tasks = BackgroundTasks()
    db = Database()
    upload_result = asyncio.run(documents_api.upload_document(
        background_tasks=tasks,
        file=UploadFile(
            filename="procurement-agreement.txt",
            file=io.BytesIO(b"Supplier agrees to the unlimited liability terms."),
        ),
        business_unit="Procurement",
        document_category="Vendor Agreement",
        confidentiality_level="Confidential",
        review_priority="High",
        document_type="MSA",
        counterparty="Vendor Ltd",
        jurisdiction="India",
        current_user=user,
        db=db,
    ))

    assert upload_result["status"] == "processing"
    assert len(tasks.tasks) == 1
    assert tasks.tasks[0][1][-1] == "Procurement"
    assert db.document.business_unit == "Procurement"
    assert db.document.llm_model_used == "nvidia:nvidia/nemotron-test"
    engine.dispose()

def test_gcp_default_can_be_activated_without_deleting_saved_provider_keys(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    BusinessUnitLLMConfigModel.__table__.create(bind=engine, checkfirst=True)
    monkeypatch.setattr(llm_config, "engine", engine)
    monkeypatch.setattr(llm_config, "SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setenv("GEMINI_API_KEY", "cloud-run-test-key")
    monkeypatch.setenv("LLM_CONFIG_ENCRYPTION_KEY", "gcp-default-test-secret")
    monkeypatch.delenv("GEMINI_LLM_MODEL", raising=False)
    try:
        llm_config.update_business_unit_llm_config(
            "Enterprise Legal", "nvidia", "nvidia-test-model", "saved-nvidia-key"
        )
        result = llm_config.use_gcp_default_for_business_unit("Enterprise Legal")
        assert result["config_source"] == "gcp_default"
        assert result["llm_model"] == "gemini-3.8-flash"
        with llm_config.SessionLocal() as db:
            saved = db.query(BusinessUnitLLMConfigModel).filter(
                BusinessUnitLLMConfigModel.business_unit == "Enterprise Legal"
            ).one()
            assert saved.is_active is False
            assert llm_config.decrypt_api_key(saved.api_key_encrypted) == "saved-nvidia-key"
        effective = llm_config.get_llm_config("Enterprise Legal")
        assert effective["provider"] == "gemini"
        assert effective["api_key"] == "cloud-run-test-key"
    finally:
        engine.dispose()


def test_saved_provider_override_wins_over_gcp_default(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    BusinessUnitLLMConfigModel.__table__.create(bind=engine, checkfirst=True)
    monkeypatch.setattr(llm_config, "engine", engine)
    monkeypatch.setattr(llm_config, "SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setenv("GEMINI_API_KEY", "cloud-run-default-key")
    monkeypatch.setenv("LLM_CONFIG_ENCRYPTION_KEY", "override-test-secret")
    try:
        llm_config.update_business_unit_llm_config(
            "Enterprise Legal", "gemini", "gemini-3.6-flash", "new-admin-key"
        )
        effective = llm_config.get_llm_config("Enterprise Legal")
        assert effective["provider"] == "gemini"
        assert effective["llm_model"] == "gemini-3.8-flash"
        assert effective["api_key"] == "new-admin-key"
        assert effective.get("is_environment_fallback") is not True
    finally:
        engine.dispose()


def test_risk_normalization_maps_model_variants_to_database_values():
    from backend.document_pipeline.clause_extraction.reasoning_service import normalize_risk_level

    assert normalize_risk_level("high risk") == "HIGH"
    assert normalize_risk_level("Critical") == "HIGH"
    assert normalize_risk_level("Moderate") == "MEDIUM"
    assert normalize_risk_level("low risk") == "LOW"
    assert normalize_risk_level("unknown", "HIGH") == "HIGH"


def test_missing_policy_reference_is_always_flagged_high(monkeypatch):
    class FakeResponse:
        content = '[{"clause_type":"General","extracted_text":"test","risk_level":"LOW","risk_rationale":"No risk."}]'

    class FakeModel:
        def invoke(self, _prompt):
            return FakeResponse()

    monkeypatch.setattr(
        "backend.document_pipeline.clause_extraction.reasoning_service.get_llm_config",
        lambda _business_unit: {
            "provider": "gemini",
            "llm_model": "gemini-3.8-flash",
            "api_key": "test-key",
        },
    )
    monkeypatch.setattr(
        "backend.document_pipeline.clause_extraction.reasoning_service.create_chat_model",
        lambda *_args, **_kwargs: FakeModel(),
    )

    result = LegalReasoningService().evaluate_risk_and_reasoning(
        [{
            "clause_type": "General",
            "extracted_text": "test",
            "rag_reference_used": "MISSING-POLICY",
            "taxonomy_risk": "HIGH",
            "confidence_score": 0.1,
        }],
        business_unit="Enterprise Legal",
    )
    assert result[0]["risk_level"] == "HIGH"

def test_persisted_high_and_missing_policy_clauses_set_manual_review_flag():
    document = SimpleNamespace(
        job_id="flagged-job",
        ocr_confidence=0,
        pages=1,
        entities_detected=0,
        requires_manual_review=False,
        review_priority="Normal",
    )

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return document

    class Database:
        def __init__(self):
            self.added = []
        def query(self, *_models):
            return Query()
        def add(self, item):
            self.added.append(item)
        def commit(self):
            pass

    db = Database()
    result = _persist_results_operation({
        "db": db,
        "job_id": "flagged-job",
        "overall_confidence": 97.5,
        "pages_count": 2,
        "final_clauses": [
            {
                "clause_type": "Liability",
                "extracted_text": "Unlimited liability",
                "risk_level": "critical",
                "rag_reference_used": "POLICY-1",
            },
            {
                "clause_type": "Unmapped clause",
                "extracted_text": "Unmapped contractual clause",
                "risk_level": "low",
                "rag_reference_used": "MISSING-POLICY",
            },
        ],
    })

    assert result["persisted_clause_count"] == 2
    assert document.requires_manual_review is True
    assert document.review_priority == "HIGH"
    assert [clause.risk_level for clause in db.added] == ["HIGH", "HIGH"]

def test_provider_error_diagnostics_redact_api_key():
    secret = "AIza-test-secret-value"
    safe = sanitize_provider_error(
        RuntimeError(f"401 invalid API key: {secret}; model not found"),
        secret,
    )
    assert secret not in safe
    assert "[REDACTED]" in safe
    assert "401" in safe
    assert "model not found" in safe


def test_provider_invocation_failure_does_not_retry_each_clause():
    class Normalizer:
        def normalize_clauses(self, clauses):
            return clauses

    class Reasoner:
        calls = 0
        def evaluate_risk_and_reasoning(self, _clauses, **_kwargs):
            self.calls += 1
            raise LLMProviderInvocationError("gemini request failed: quota exceeded")

    reasoner = Reasoner()
    state = {
        "normalization_service": Normalizer(),
        "reasoning_service": reasoner,
        "enriched_candidates": [
            {"clause_type": "Liability", "extracted_text": "Unlimited liability"},
            {"clause_type": "Termination", "extracted_text": "Convenience termination"},
            {"clause_type": "Payment", "extracted_text": "Late payment interest"},
        ],
        "business_unit": "Enterprise Legal",
        "user_role": "Admin",
    }

    with pytest.raises(LLMProviderInvocationError, match="quota exceeded"):
        _evaluate_clauses_operation(state)

    assert reasoner.calls == 1

def test_failed_clause_analysis_marks_document_for_manual_review():
    document = SimpleNamespace(
        job_id="failed-analysis-job",
        requires_manual_review=False,
        review_priority="Normal",
    )

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return document

    class Database:
        def __init__(self):
            self.committed = False

        def query(self, *_models):
            return Query()

        def commit(self):
            self.committed = True

    db = Database()
    _flag_failed_analysis_for_manual_review(db, "failed-analysis-job")

    assert db.committed is True
    assert document.requires_manual_review is True
    assert document.review_priority == "HIGH"



def test_active_provider_lookup_matches_legacy_business_unit_case_and_whitespace(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    BusinessUnitLLMConfigModel.__table__.create(bind=engine, checkfirst=True)
    monkeypatch.setattr(llm_config, "engine", engine)
    monkeypatch.setattr(llm_config, "SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setenv("LLM_CONFIG_ENCRYPTION_KEY", "business-unit-normalization-secret")
    try:
        llm_config.update_business_unit_llm_config(
            "Enterprise Legal", "nvidia", "nvidia/nemotron-test", "saved-nvidia-key"
        )
        effective = llm_config.get_llm_config("  enterprise legal  ")
        assert effective["provider"] == "nvidia"
        assert effective["llm_model"] == "nvidia/nemotron-test"
        assert effective["api_key"] == "saved-nvidia-key"
    finally:
        engine.dispose()


def test_nvidia_chat_client_uses_extended_transport_timeout(monkeypatch):
    captured = {}
    fake_module = SimpleNamespace(
        ChatNVIDIA=lambda **kwargs: captured.update(kwargs) or object()
    )
    monkeypatch.setitem(sys.modules, "langchain_nvidia_ai_endpoints", fake_module)

    llm_config.create_chat_model(
        "nvidia", "nvidia/nemotron-test", "test-nvidia-key"
    )

    assert captured["model"] == "nvidia/nemotron-test"
    assert captured["api_key"] == "test-nvidia-key"
    assert captured["timeout"] == 180



def test_nvidia_admin_connection_test_uses_plain_chat_completion(monkeypatch):
    captured = {}

    class FakeNvidiaModel:
        def invoke(self, prompt):
            captured["prompt"] = prompt
            return SimpleNamespace(content="OK")

    def fake_invoke_nvidia(model, api_key, prompt, *, max_tokens):
        captured.update({
            "provider": "nvidia",
            "model": model,
            "api_key": api_key,
            "prompt": prompt,
            "max_tokens": max_tokens,
        })
        return "OK"

    monkeypatch.setattr(admin_routes, "invoke_nvidia_chat_completion", fake_invoke_nvidia)

    admin_routes._test_dynamic_llm_connection(
        "nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b", "test-key"
    )

    assert captured["provider"] == "nvidia"
    assert captured["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert captured["api_key"] == "test-key"
    assert captured["max_tokens"] == 64
    assert "exactly the uppercase token OK" in captured["prompt"]


def test_nvidia_direct_completion_disables_nemotron_thinking(monkeypatch):
    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content='{"analyses": []}', reasoning_content=None),
                finish_reason="stop",
            )])

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=FakeCompletions())
    )
    fake_openai = SimpleNamespace(OpenAI=lambda **kwargs: (
        captured.update({"client": kwargs}) or fake_client
    ))
    monkeypatch.setitem(sys.modules, "openai", fake_openai)

    result = llm_config.invoke_nvidia_chat_completion(
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "test-nvidia-key",
        "Return JSON only.",
        max_tokens=6144,
    )

    assert result == '{"analyses": []}'
    assert captured["client"]["base_url"] == "https://integrate.api.nvidia.com/v1"
    assert captured["client"]["api_key"] == "test-nvidia-key"
    assert captured["max_tokens"] == 6144
    assert captured["client"]["timeout"] == 75.0
    assert captured["client"]["max_retries"] == 0
    assert captured["stream"] is False
    assert captured["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False


def test_nvidia_empty_final_content_returns_empty_for_clause_fallback(monkeypatch):
    class FakeCompletions:
        def create(self, **_kwargs):
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=None, reasoning_content="internal reasoning only"),
                finish_reason="stop",
            )])

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=FakeCompletions())
    )
    fake_openai = SimpleNamespace(OpenAI=lambda **_kwargs: fake_client)
    monkeypatch.setitem(sys.modules, "openai", fake_openai)

    result = llm_config.invoke_nvidia_chat_completion(
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "test-nvidia-key",
        "Return JSON only.",
        max_tokens=2048,
        timeout_seconds=30,
    )

    assert result == ""


def test_owner_account_cannot_disable_itself():
    owner = SimpleNamespace(id=1, email=OWNER_ADMIN_EMAIL, is_active=True)

    class Query:
        def filter(self, *_conditions):
            return self
        def first(self):
            return owner

    class Database:
        def query(self, *_models):
            return Query()

    with pytest.raises(HTTPException) as error:
        asyncio.run(admin_routes.set_managed_user_status(
            1,
            admin_routes.UserStatusRequest(is_active=False),
            SimpleNamespace(email=OWNER_ADMIN_EMAIL, role="Admin"),
            Database(),
        ))
    assert error.value.status_code == 409
    assert owner.is_active is True


def test_governance_review_blocks_cross_business_unit_access():
    document = SimpleNamespace(job_id="job-1", business_unit="Procurement", review_status="PENDING_REVIEW")

    class Query:
        def filter(self, *_conditions):
            return self
        def first(self):
            return document

    class Database:
        def query(self, *_models):
            return Query()

    user = SimpleNamespace(email="legal.user@example.com", role="Legal Analyst", business_unit="Enterprise Legal")
    with pytest.raises(HTTPException) as error:
        asyncio.run(governance.submit_review(
            governance.GovernanceReviewRequest(job_id="job-1", action=governance.ReviewActionEnum.APPROVED),
            user,
            Database(),
        ))
    assert error.value.status_code == 403


def test_owner_can_review_cross_business_unit_and_persist_status():
    document = SimpleNamespace(job_id="job-2", business_unit="Procurement", review_status="PENDING_REVIEW")
    added = []

    class Query:
        def filter(self, *_conditions):
            return self
        def first(self):
            return document

    class Database:
        def query(self, *_models):
            return Query()
        def add(self, value):
            added.append(value)
        def commit(self):
            self.committed = True

    db = Database()
    owner = SimpleNamespace(email=OWNER_ADMIN_EMAIL, role="Admin", business_unit="Enterprise Legal")
    result = asyncio.run(governance.submit_review(
        governance.GovernanceReviewRequest(job_id="job-2", action=governance.ReviewActionEnum.APPROVED),
        owner,
        db,
    ))
    assert result["status"] == "success"
    assert document.review_status == "ACCEPT"
    assert db.committed is True
    assert len(added) == 1


def test_non_admin_cannot_override_final_admin_governance_decision():
    document = SimpleNamespace(job_id="job-3", business_unit="Enterprise Legal", review_status="ADMIN_REJECT")
    user = SimpleNamespace(email="legal.user@example.com", role="Legal Analyst", business_unit="Enterprise Legal")

    class Query:
        def filter(self, *_conditions):
            return self
        def first(self):
            return document

    class Database:
        def query(self, *_models):
            return Query()

    with pytest.raises(HTTPException) as error:
        asyncio.run(governance.submit_review(
            governance.GovernanceReviewRequest(job_id="job-3", action=governance.ReviewActionEnum.APPROVED),
            user,
            Database(),
        ))
    assert error.value.status_code == 409


def test_edited_clause_accepts_explicit_field_and_legacy_payload_alias():
    explicit = review.EditedClause(id=10, edited_text="Accepted replacement wording.")
    legacy = review.EditedClause(id=11, extracted_text="Legacy client replacement wording.")
    assert explicit.edited_text == "Accepted replacement wording."
    assert legacy.edited_text == "Legacy client replacement wording."


def test_owner_approval_cannot_downgrade_owner_role():
    owner = SimpleNamespace(
        id=1,
        email=OWNER_ADMIN_EMAIL,
        approval_status="PENDING",
        role="Compliance Officer",
        is_active=False,
        approved_by=None,
        approved_at=None,
        full_name="Project Owner",
        business_unit="Enterprise Legal",
    )

    class Query:
        def filter(self, *_conditions):
            return self
        def first(self):
            return owner

    class Database:
        def query(self, *_models):
            return Query()
        def commit(self):
            self.committed = True
        def refresh(self, _user):
            pass

    db = Database()
    result = asyncio.run(admin_routes.approve_pending_user(
        1,
        admin_routes.UserApprovalRequest(role="Compliance Officer"),
        SimpleNamespace(email=OWNER_ADMIN_EMAIL, role="Admin"),
        db,
    ))
    assert result["user"]["role"] == "Admin"
    assert owner.is_active is True
    assert owner.approval_status == "APPROVED"
    assert db.committed is True


def test_review_edit_preserves_original_clause_and_stores_accepted_text():
    document = SimpleNamespace(job_id="job-edit", business_unit="Enterprise Legal", review_status="PENDING_REVIEW")
    clause = SimpleNamespace(
        id=15,
        job_id="job-edit",
        extracted_text="Original contract wording.",
        edited_text=None,
        edited_at=None,
        edited_by=None,
    )
    added = []

    class Query:
        def __init__(self, result):
            self.result = result
        def filter(self, *_conditions):
            return self
        def first(self):
            return self.result

    class Database:
        def query(self, model):
            return Query(document if model is DocumentModel else clause)
        def add(self, value):
            added.append(value)
        def commit(self):
            self.committed = True

    user = SimpleNamespace(
        id=7,
        email="reviewer@example.com",
        role="Legal Analyst",
        business_unit="Enterprise Legal",
    )
    result = asyncio.run(review.process_review_action(
        review.ReviewActionRequest(
            job_id="job-edit",
            action="EDIT",
            edited_clauses=[{"id": 15, "edited_text": "Accepted replacement wording."}],
        ),
        user,
        Database(),
    ))
    assert result["status"] == "success"
    assert clause.extracted_text == "Original contract wording."
    assert clause.edited_text == "Accepted replacement wording."
    assert document.review_status == "PENDING_REVIEW"
