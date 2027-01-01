import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func

from backend.database import SessionLocal, engine
from backend.models import BusinessUnitLLMConfigModel, SystemConfigModel

SUPPORTED_LLM_PROVIDERS = {"nvidia", "gemini", "openai", "claude"}
DEFAULT_PROVIDER_SCOPE = "__default__"


def _business_unit_filter(business_unit: str):
    """Match legacy business-unit values despite case or surrounding whitespace."""
    normalized = (business_unit or "").strip().casefold()
    return func.lower(func.trim(BusinessUnitLLMConfigModel.business_unit)) == normalized
DEFAULT_GEMINI_REASONING_MODEL = "gemini-3.8-flash"
DEPRECATED_GEMINI_REASONING_MODELS = {
    "gemini-2.5-pro",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
}


def resolve_gemini_model(model: str | None) -> str:
    """Move retired or restricted Gemini model IDs to the supported default."""
    requested = (model or "").strip()
    configured_default = (os.getenv("GEMINI_LLM_MODEL") or DEFAULT_GEMINI_REASONING_MODEL).strip()
    if configured_default.lower() in DEPRECATED_GEMINI_REASONING_MODELS:
        configured_default = DEFAULT_GEMINI_REASONING_MODEL
    if not requested or requested.lower() in DEPRECATED_GEMINI_REASONING_MODELS:
        return configured_default
    return requested


def get_gcp_default_llm_config() -> dict:
    """Return the Cloud Run Gemini default without exposing its key to API callers."""
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    model = resolve_gemini_model(os.getenv("GEMINI_LLM_MODEL"))
    return {
        "provider": "gemini",
        "llm_model": model,
        "api_key": api_key,
        "is_configured": bool(api_key),
        "is_active": False,
        "is_environment_fallback": True,
    }


def _fernet() -> Fernet:
    secret = os.getenv("LLM_CONFIG_ENCRYPTION_KEY") or os.getenv("JWT_SECRET", "")
    if not secret:
        raise RuntimeError("LLM_CONFIG_ENCRYPTION_KEY or JWT_SECRET must be configured.")
    derived_key = hashlib.sha256(b"tata-ai-llm-config:" + secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived_key))


def encrypt_api_key(api_key: str) -> str:
    return _fernet().encrypt(api_key.encode("utf-8")).decode("ascii")


def _fernet_for_secret(secret: str) -> Fernet:
    derived_key = hashlib.sha256(b"tata-ai-llm-config:" + secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived_key))


def decrypt_api_key(encrypted_key: str) -> str:
    candidates = [os.getenv("LLM_CONFIG_ENCRYPTION_KEY"), os.getenv("JWT_SECRET")]
    last_error: Exception | None = None
    for secret in candidates:
        if not secret:
            continue
        try:
            return _fernet_for_secret(secret).decrypt(encrypted_key.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as exc:
            last_error = exc
            continue
    raise RuntimeError("The stored provider key cannot be decrypted.") from last_error


def ensure_business_unit_llm_config_table():
    BusinessUnitLLMConfigModel.__table__.create(bind=engine, checkfirst=True)


def get_business_unit_llm_configs(business_unit: str) -> list[dict]:
    ensure_business_unit_llm_config_table()
    db = SessionLocal()
    try:
        rows = (
            db.query(BusinessUnitLLMConfigModel)
            .filter(_business_unit_filter(business_unit))
            .order_by(BusinessUnitLLMConfigModel.updated_at.desc(), BusinessUnitLLMConfigModel.id.desc())
            .all()
        )
        return [
            {
                "provider": row.provider,
                "llm_model": resolve_gemini_model(row.llm_model) if row.provider == "gemini" else row.llm_model,
                "is_configured": bool(row.api_key_encrypted),
                "is_active": bool(row.is_active),
            }
            for row in rows
        ]
    finally:
        db.close()


def get_business_unit_provider_config(business_unit: str, provider: str) -> dict:
    ensure_business_unit_llm_config_table()
    db = SessionLocal()
    try:
        row = (
            db.query(BusinessUnitLLMConfigModel)
            .filter(
                _business_unit_filter(business_unit),
                BusinessUnitLLMConfigModel.provider == provider,
            )
            .order_by(BusinessUnitLLMConfigModel.updated_at.desc(), BusinessUnitLLMConfigModel.id.desc())
            .first()
        )
        if not row:
            return {"business_unit": business_unit, "provider": provider, "llm_model": "", "api_key": "", "is_active": False}
        return {
            "business_unit": row.business_unit,
            "provider": row.provider,
            "llm_model": resolve_gemini_model(row.llm_model) if row.provider == "gemini" else row.llm_model,
            "api_key": decrypt_api_key(row.api_key_encrypted),
            "is_active": bool(row.is_active),
        }
    finally:
        db.close()


def update_business_unit_llm_config(
    business_unit: str,
    provider: str,
    llm_model: str,
    api_key: str | None,
) -> dict:
    business_unit = (business_unit or "").strip()
    normalized_provider = provider.strip().lower()
    if normalized_provider not in SUPPORTED_LLM_PROVIDERS:
        raise ValueError("Unsupported LLM provider.")
    if not business_unit.strip() or not llm_model.strip():
        raise ValueError("Business unit and model are required.")

    ensure_business_unit_llm_config_table()
    db = SessionLocal()
    try:
        row = (
            db.query(BusinessUnitLLMConfigModel)
            .filter(
                _business_unit_filter(business_unit),
                BusinessUnitLLMConfigModel.provider == normalized_provider,
            )
            .order_by(BusinessUnitLLMConfigModel.updated_at.desc(), BusinessUnitLLMConfigModel.id.desc())
            .first()
        )
        clean_key = api_key.strip() if api_key and api_key.strip() else None
        if not row and not clean_key:
            raise ValueError("A provider API key is required for the first configuration.")
        if not row:
            row = BusinessUnitLLMConfigModel(
                business_unit=business_unit,
                provider=normalized_provider,
                llm_model=(resolve_gemini_model(llm_model) if normalized_provider == "gemini" else llm_model.strip()),
                api_key_encrypted=encrypt_api_key(clean_key),
            )
            db.add(row)
        else:
            row.llm_model = resolve_gemini_model(llm_model) if normalized_provider == "gemini" else llm_model.strip()
            if clean_key:
                row.api_key_encrypted = encrypt_api_key(clean_key)

        for configured_provider in (
            db.query(BusinessUnitLLMConfigModel)
            .filter(_business_unit_filter(business_unit))
            .all()
        ):
            configured_provider.is_active = False
        row.is_active = True
        db.commit()
        db.refresh(row)
        return {
            "business_unit": row.business_unit,
            "provider": row.provider,
            "llm_model": resolve_gemini_model(row.llm_model) if normalized_provider == "gemini" else row.llm_model,
            "is_configured": bool(row.api_key_encrypted),
            "is_active": bool(row.is_active),
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def use_gcp_default_for_business_unit(business_unit: str) -> dict:
    """Deactivate saved provider overrides so the Cloud Run Gemini key becomes active."""
    business_unit = (business_unit or "").strip()
    if not business_unit:
        raise ValueError("Business unit is required.")
    default_config = get_gcp_default_llm_config()
    if not default_config["is_configured"]:
        raise ValueError(
            "The Cloud Run Gemini default is not configured. Add the GEMINI_API_KEY "
            "Secret Manager secret and grant the backend runtime service account access."
        )

    ensure_business_unit_llm_config_table()
    db = SessionLocal()
    try:
        rows = (
            db.query(BusinessUnitLLMConfigModel)
            .filter(_business_unit_filter(business_unit))
            .all()
        )
        for row in rows:
            row.is_active = False
        db.commit()
        return {
            "business_unit": business_unit,
            "provider": default_config["provider"],
            "llm_model": default_config["llm_model"],
            "is_configured": True,
            "config_source": "gcp_default",
            "disabled_overrides": len(rows),
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def use_global_default_for_business_unit(business_unit: str) -> dict:
    """Disable local overrides for a unit so it inherits the shared Admin default."""
    business_unit = (business_unit or "").strip()
    if not business_unit or business_unit.casefold() == DEFAULT_PROVIDER_SCOPE:
        raise ValueError("Choose a specific business unit to inherit the shared default.")

    ensure_business_unit_llm_config_table()
    db = SessionLocal()
    try:
        global_default = (
            db.query(BusinessUnitLLMConfigModel)
            .filter(
                _business_unit_filter(DEFAULT_PROVIDER_SCOPE),
                BusinessUnitLLMConfigModel.is_active.is_(True),
            )
            .order_by(
                BusinessUnitLLMConfigModel.updated_at.desc(),
                BusinessUnitLLMConfigModel.id.desc(),
            )
            .first()
        )
        if not global_default:
            raise ValueError("No shared Admin provider default is configured yet.")

        rows = (
            db.query(BusinessUnitLLMConfigModel)
            .filter(_business_unit_filter(business_unit))
            .all()
        )
        active_override_count = sum(1 for row in rows if row.is_active)
        for row in rows:
            row.is_active = False
        db.commit()
        return {
            "business_unit": business_unit,
            "provider": global_default.provider,
            "llm_model": global_default.llm_model,
            "is_configured": bool(global_default.api_key_encrypted),
            "config_source": "global_default",
            "disabled_overrides": active_override_count,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def set_global_default_from_business_unit(business_unit: str) -> dict:
    """Copy a configured active business-unit provider into the shared Admin default."""
    source = get_llm_config(business_unit)
    if source.get("config_source") != "admin_override":
        raise ValueError(
            "Select a business unit with an active Admin-saved provider before setting the global default."
        )
    return update_business_unit_llm_config(
        DEFAULT_PROVIDER_SCOPE,
        source["provider"],
        source["llm_model"],
        source["api_key"],
    )


def invoke_nvidia_chat_completion(
    model: str,
    api_key: str,
    prompt: str,
    *,
    max_tokens: int = 6144,
) -> str:
    """Call NVIDIA's OpenAI-compatible endpoint with Nemotron thinking disabled.

    Nemotron 3.5 can emit its reasoning separately from message.content when
    thinking is enabled. Clause JSON must be in the final content field, so use
    NVIDIA's documented chat_template_kwargs switch to request a direct answer.
    """
    from openai import OpenAI

    client = OpenAI(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key=api_key,
        timeout=180.0,
        max_retries=1,
    )
    completion = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=max_tokens,
        stream=False,
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )
    if not completion.choices:
        raise RuntimeError("NVIDIA returned no completion choices.")
    message = completion.choices[0].message
    content = (getattr(message, "content", None) or "").strip()
    if not content:
        finish_reason = getattr(completion.choices[0], "finish_reason", None)
        reasoning = getattr(message, "reasoning_content", None)
        reasoning_note = (
            f" The provider returned {len(reasoning)} reasoning characters but no final content."
            if isinstance(reasoning, str) and reasoning else ""
        )
        raise RuntimeError(
            f"NVIDIA returned an empty final answer (finish_reason={finish_reason}).{reasoning_note}"
        )
    return content


def create_chat_model(
    provider: str,
    model: str,
    api_key: str,
    *,
    temperature: float = 0,
    max_completion_tokens: int | None = None,
):
    normalized_provider = provider.strip().lower()
    if normalized_provider == "nvidia":
        from langchain_nvidia_ai_endpoints import ChatNVIDIA
        model_options = {
            "model": model,
            "api_key": api_key,
            "temperature": temperature,
            "timeout": 180,
        }
        if max_completion_tokens is not None:
            model_options["max_completion_tokens"] = max_completion_tokens
        return ChatNVIDIA(**model_options)
    if normalized_provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=model, api_key=api_key, temperature=temperature, max_retries=1, timeout=45)
    if normalized_provider == "openai":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=model, api_key=api_key, temperature=temperature)
    if normalized_provider == "claude":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=model, api_key=api_key, temperature=temperature)
    raise ValueError("Unsupported LLM provider.")

def ensure_system_config_table():
    """Ensure SystemConfigModel table exists in PostgreSQL.

    This is called lazily on first use rather than at module import time,
    avoiding issues when the database is not yet initialized.
    """
    try:
        SystemConfigModel.__table__.create(bind=engine, checkfirst=True)
    except Exception:
        # Table may already exist or other transient errors - not critical
        pass

def get_llm_config(business_unit: str | None = None):
    """
    Resolve a business-unit override first, then the Admin-managed global default.
    The Cloud Run Gemini secret is only an explicit fallback for a business unit
    whose saved provider rows have all been deactivated by the Admin action.
    A brand-new business unit never silently inherits an unavailable Gemini model.
    """
    if business_unit:
        ensure_business_unit_llm_config_table()
        normalized_unit = (business_unit or "").strip()
        db = SessionLocal()
        try:
            config = (
                db.query(BusinessUnitLLMConfigModel)
                .filter(
                    _business_unit_filter(normalized_unit),
                    BusinessUnitLLMConfigModel.is_active.is_(True),
                )
                .order_by(
                    BusinessUnitLLMConfigModel.updated_at.desc(),
                    BusinessUnitLLMConfigModel.id.desc(),
                )
                .first()
            )
            if config:
                return {
                    "business_unit": normalized_unit,
                    "provider": config.provider,
                    "llm_model": (
                        resolve_gemini_model(config.llm_model)
                        if config.provider == "gemini"
                        else config.llm_model
                    ),
                    "api_key": decrypt_api_key(config.api_key_encrypted),
                    "is_configured": bool(config.api_key_encrypted),
                    "config_source": (
                        "global_default"
                        if normalized_unit.casefold() == DEFAULT_PROVIDER_SCOPE
                        else "admin_override"
                    ),
                }

            if normalized_unit.casefold() != DEFAULT_PROVIDER_SCOPE:
                default_config = (
                    db.query(BusinessUnitLLMConfigModel)
                    .filter(
                        _business_unit_filter(DEFAULT_PROVIDER_SCOPE),
                        BusinessUnitLLMConfigModel.is_active.is_(True),
                    )
                    .order_by(
                        BusinessUnitLLMConfigModel.updated_at.desc(),
                        BusinessUnitLLMConfigModel.id.desc(),
                    )
                    .first()
                )
                if default_config:
                    return {
                        "business_unit": normalized_unit,
                        "provider": default_config.provider,
                        "llm_model": (
                            resolve_gemini_model(default_config.llm_model)
                            if default_config.provider == "gemini"
                            else default_config.llm_model
                        ),
                        "api_key": decrypt_api_key(default_config.api_key_encrypted),
                        "is_configured": bool(default_config.api_key_encrypted),
                        "config_source": "global_default",
                        "inherited_from": DEFAULT_PROVIDER_SCOPE,
                    }

                # Preserve the explicit per-business-unit "Use GCP Default"
                # action, but do not apply Gemini 3.8 to a new BU implicitly.
                saved_rows = (
                    db.query(BusinessUnitLLMConfigModel)
                    .filter(_business_unit_filter(normalized_unit))
                    .all()
                )
                if saved_rows:
                    default_config = get_gcp_default_llm_config()
                    if default_config["is_configured"]:
                        return {
                            "business_unit": normalized_unit,
                            **default_config,
                            "config_source": "gcp_default",
                            "is_configured": True,
                        }

            return {
                "business_unit": normalized_unit,
                "provider": "",
                "llm_model": "",
                "api_key": "",
                "is_configured": False,
                "is_active": False,
                "config_source": "unconfigured",
            }
        finally:
            db.close()

    db = SessionLocal()
    try:
        ensure_system_config_table()
        config = db.query(SystemConfigModel).filter(SystemConfigModel.config_key == "default").first()
        if config:
            return {
                "llm_model": config.llm_model,
                "embedding_model": config.embedding_model,
                "api_key": config.api_key,
            }
        return {
            "llm_model": "",
            "embedding_model": "",
            "api_key": "",
        }
    except Exception as exc:
        print(f"Database Config Read Error: {type(exc).__name__}")
        return {"llm_model": "", "embedding_model": "", "api_key": ""}
    finally:
        db.close()


def update_llm_config(new_key: str = None, llm_model: str = None, embedding_model: str = None):
    """Updates runtime configuration and permanently persists to PostgreSQL ONLY."""
    db = SessionLocal()
    try:
        # Ensure table exists before updating
        ensure_system_config_table()

        # Check if config exists, if not create it
        config = db.query(SystemConfigModel).filter(SystemConfigModel.config_key == "default").first()
        if not config:
            config = SystemConfigModel(config_key="default")
            db.add(config)

        # Update the provided values
        if new_key and new_key.strip():
            config.api_key = new_key.strip()
            # 🚀 Removed os.environ overwrite to prevent cross-contamination of keys

        if llm_model and llm_model.strip():
            config.llm_model = llm_model.strip()

        if embedding_model and embedding_model.strip():
            config.embedding_model = embedding_model.strip()

        db.commit()
        db.refresh(config)

        return {
            "llm_model": config.llm_model,
            "embedding_model": config.embedding_model,
            "api_key": config.api_key
        }
    except Exception as e:
        db.rollback()
        raise e
    finally:
        db.close()
