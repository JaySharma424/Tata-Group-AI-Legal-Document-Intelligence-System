from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
from backend.api.v1.admin_auth import check_is_admin
from backend.api.v1.auth import get_current_user
from backend.models import UserModel
from backend.services.llm_config import get_llm_config, update_llm_config

def require_admin_user(current_user: UserModel = Depends(get_current_user)) -> UserModel:
    if not check_is_admin(current_user):
        raise HTTPException(status_code=403, detail="Administrator access required.")
    return current_user


router = APIRouter(dependencies=[Depends(require_admin_user)])

class LLMConfigRequest(BaseModel):
    api_key: Optional[str] = None
    llm_model: Optional[str] = None
    embedding_model: Optional[str] = None

@router.get("/admin/llm-config")
async def get_config():
    config = get_llm_config()
    raw_key = config.get("api_key", "")
    return {
        "status": "success",
        "llm_model": config.get("llm_model", "gemini-2.0-flash-lite"),
        "embedding_model": config.get("embedding_model", "gemini-embedding-001"),
        "is_configured": bool(raw_key)
    }

@router.post("/admin/llm-config")
async def update_config(req: LLMConfigRequest):
    try:
        updated = update_llm_config(
            new_key=req.api_key,
            llm_model=req.llm_model,
            embedding_model=req.embedding_model
        )
        return {
            "status": "success",
            "message": "LLM Settings Updated Successfully!",
            "data": {
                "llm_model": updated["llm_model"],
                "embedding_model": updated["embedding_model"],
                "is_configured": bool(updated.get("api_key")),
            },
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to update LLM configuration.") from e

# =====================================================================
# 🚀 NEW: DYNAMIC CONNECTION TESTER
# =====================================================================
def _test_dynamic_llm_connection(model_name: str, api_key: str) -> str:
    """Dynamically tests the correct API provider based on the model string."""
    model_lower = model_name.lower()
    test_prompt = "Connection test. Respond exactly with the word: OK"
    
    if "gpt" in model_lower:
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=model_name, api_key=api_key, max_retries=1).invoke(test_prompt).content
    elif "claude" in model_lower:
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=model_name, api_key=api_key, max_retries=1).invoke(test_prompt).content
    elif "nvidia" in model_lower or "nemotron" in model_lower:
        from langchain_nvidia_ai_endpoints import ChatNVIDIA
        return ChatNVIDIA(model=model_name, api_key=api_key).invoke(test_prompt).content
    elif "llama" in model_lower or "mixtral" in model_lower or "mistral" in model_lower:
        from langchain_groq import ChatGroq
        return ChatGroq(model=model_name, api_key=api_key).invoke(test_prompt).content
    else:
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=model_name, google_api_key=api_key, max_retries=1).invoke(test_prompt).content

@router.post("/admin/llm-config/test")
async def test_llm_connection(req: LLMConfigRequest):
    """Validates the key and model connectivity directly with the respective AI provider."""
    key = req.api_key if req.api_key else get_llm_config().get("api_key")
    model = req.llm_model if req.llm_model else get_llm_config().get("llm_model", "gemini-2.0-flash-lite")
    
    if not key:
        raise HTTPException(status_code=400, detail="No API Key provided for testing.")
        
    try:
        response_text = _test_dynamic_llm_connection(model, key)
        return {"status": "success", "message": f"Successfully connected to {model}!", "response": response_text}
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"LLM connection failed for {model}. Verify provider access and configuration.",
        ) from e
