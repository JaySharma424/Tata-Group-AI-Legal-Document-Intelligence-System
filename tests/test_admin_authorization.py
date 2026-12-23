from types import SimpleNamespace
import asyncio

import pytest
from fastapi import HTTPException

from backend.api.v1 import admin_routes
from backend.api.v1 import auth
from backend.api.v1.admin_auth import check_is_admin, resolve_user_role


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
            "email": "legal.admin@tata.com",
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

    response = asyncio.run(
        auth.google_login(
            auth.GoogleLoginRequest(credential="verified-google-credential"),
            db=Database(),
        )
    )

    assert response["user"]["role"] == "Admin"
    assert token_data["auth_provider"] == "google"


def test_llm_config_never_returns_key_material(monkeypatch):
    secret = "sensitive-provider-key"
    monkeypatch.setattr(
        admin_routes,
        "get_llm_config",
        lambda: {
            "api_key": secret,
            "llm_model": "gemini-test",
            "embedding_model": "gemini-embedding-001",
        },
    )
    monkeypatch.setattr(
        admin_routes,
        "update_llm_config",
        lambda **_: {
            "api_key": secret,
            "llm_model": "gemini-test",
            "embedding_model": "gemini-embedding-001",
        },
    )

    get_result = asyncio.run(admin_routes.get_config())
    post_result = asyncio.run(admin_routes.update_config(admin_routes.LLMConfigRequest(api_key=secret)))

    assert get_result["is_configured"] is True
    assert "masked_api_key" not in get_result
    assert secret not in str(get_result)
    assert secret not in str(post_result)
