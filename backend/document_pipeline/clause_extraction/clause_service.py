import json
import re
from dotenv import load_dotenv

load_dotenv()

from backend.services.rag_service import RAGKnowledgeService
from backend.document_pipeline.normalization.normalization_service import ClauseNormalizationService
from backend.document_pipeline.clause_extraction.reasoning_service import LegalReasoningService
from backend.services.llm_config import create_chat_model, get_llm_config

# =====================================================================
# 🚀 NEW: DYNAMIC LLM ROUTER
# =====================================================================
def _invoke_dynamic_llm(prompt: str, provider: str, model_name: str, api_key: str) -> str:
    response = create_chat_model(provider, model_name, api_key).invoke(prompt)
    if isinstance(response.content, str):
        return response.content
    return json.dumps(response.content)
# =====================================================================

class ClauseService:
    def __init__(self):
        self.rag_service = RAGKnowledgeService()
        self.normalization_service = ClauseNormalizationService()
        self.reasoning_service = LegalReasoningService()

    def _dynamic_fallback_evaluation(self, ocr_text: str, user_role: str):
        text_lower = ocr_text.lower() if ocr_text else ""
        base_confidence = 0.78
        length_bonus = min(len(text_lower) / 4000, 0.18)
        confidence_score = round(base_confidence + length_bonus, 2)

        high_risk_keywords = ["indemn", "liability", "penalty", "termination", "breach", "damages", "exclusive"]
        medium_risk_keywords = ["confidential", "jurisdiction", "governing law", "dispute", "warranty"]

        risk_level = "LOW"
        risk_rationale = f"- Dynamically evaluated for {user_role}.\n- Standard provisions detected with minimal regulatory exposure."

        if any(kw in text_lower for kw in high_risk_keywords):
            risk_level = "HIGH"
            risk_rationale = f"- Dynamically flagged for {user_role}.\n- High-risk legal exposure keywords (indemnity/liability/penalties) identified in text."
        elif any(kw in text_lower for kw in medium_risk_keywords):
            risk_level = "MEDIUM"
            risk_rationale = f"- Dynamically flagged for {user_role}.\n- Requires secondary legal review due to jurisdiction or confidentiality terms."

        snippet = ocr_text[:300].replace('\n', ' ') if ocr_text else "Standard enterprise document terms."
        
        return [
            {
                "clause_type": "GENERAL PROVISION & COMPLIANCE",
                "extracted_text": snippet,
                "confidence_score": confidence_score,
                "risk_level": risk_level,
                "risk_rationale": risk_rationale,
                "involved_party": "Enterprise Stakeholders & Counterparty",
                "rag_reference_used": "POL-IND-2026-01",
                "page_reference": "N/A",
                "obligation_owner": "N/A",
                "recommended_action": "Review Document"
            }
        ]

    def extract_clauses(self, ocr_text: str, file_path: str = None, user_role: str = "Senior Reviewer", business_unit: str = "Enterprise"):
        retrieved_references = self.rag_service.semantic_search(ocr_text, top_k=5)
        rag_context_str = json.dumps(retrieved_references, indent=2)

        config = get_llm_config(business_unit)
        api_key = config.get("api_key", "")
        selected_llm = config.get("llm_model", "")
        provider = config.get("provider", "")
        if not api_key or not selected_llm or not provider:
            raise RuntimeError(f"No active extraction provider is configured for {business_unit}.")

        prompt = f"""
        You are Aadhya, an expert Enterprise Legal Intelligence AI for Tata Group.
        Analyze the provided document text for the '{business_unit}' business unit.
        The user reviewing this document holds the role of: {user_role}.
        
        APPROVED ENTERPRISE RAG CONTEXT:
        {rag_context_str}

        CRITICAL SPECIFICATION INSTRUCTIONS:
        You must output a strictly formatted JSON array addressing the following stages:

        1. (Contract Summary & Obligations): The FIRST object MUST be a "Document Summary" mapping out parties, key dates, and core obligations.
        2. (Missing Clauses): The SECOND object MUST be type "Missing Expected Clauses". Identify standard legal protections (e.g., Indemnity, Data Privacy) that are dangerously absent based on the document type.
        3. (Risk Extraction): Extract 2 to 4 material clauses. Evaluate risk (HIGH/MEDIUM/LOW) against the RAG Context.

        Each JSON object in the array must contain exactly these keys:
           - "clause_type", "extracted_text", "confidence_score", "risk_level", "risk_rationale", "involved_party", "rag_reference_used", "page_reference", "obligation_owner", "recommended_action"

        Document Text to Analyze:
        {ocr_text}
        """

        raw_text = _invoke_dynamic_llm(prompt, provider, selected_llm, api_key).strip()
        match = re.search(r'\[.*\]', raw_text, re.DOTALL)
        if not match:
            raise RuntimeError("The configured provider returned no valid clause JSON.")
        raw_clauses = json.loads(match.group(0))
        if not isinstance(raw_clauses, list) or not raw_clauses:
            raise RuntimeError("The configured provider returned no clauses.")
        print(f"Successfully extracted {len(raw_clauses)} clauses using {provider}:{selected_llm}.")

        normalized_clauses = self.normalization_service.normalize_clauses(raw_clauses)
        final_evaluated_clauses = self.reasoning_service.evaluate_risk_and_reasoning(
            normalized_clauses, business_unit=business_unit, user_role=user_role
        )

        return final_evaluated_clauses

def extract_clauses(ocr_text: str, file_path: str = None, user_role: str = "Senior Reviewer", business_unit: str = "Enterprise"):
    service = ClauseService()
    return service.extract_clauses(ocr_text, file_path=file_path, user_role=user_role, business_unit=business_unit)
