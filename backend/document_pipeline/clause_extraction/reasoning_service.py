import json
import re
from typing import Any, Dict, List
from backend.services.llm_config import create_chat_model, get_llm_config, invoke_nvidia_chat_completion


CLAUSE_ANALYSIS_RESPONSE_SCHEMA: Dict[str, Any] = {
    "title": "ClauseAnalysisResponse",
    "type": "object",
    "properties": {
        "analyses": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "clause_type": {"type": "string"},
                    "extracted_text": {"type": "string"},
                    "confidence_score": {"type": "number"},
                    "risk_level": {"type": "string", "enum": ["HIGH", "MEDIUM", "LOW"]},
                    "risk_rationale": {"type": "string"},
                    "involved_party": {"type": "string"},
                    "rag_reference_used": {"type": "string"},
                    "page_reference": {"type": "string"},
                    "obligation_owner": {"type": "string"},
                    "recommended_action": {"type": "string"},
                    "proposed_redline": {"type": ["string", "null"]},
                },
                "required": [
                    "clause_type",
                    "extracted_text",
                    "confidence_score",
                    "risk_level",
                    "risk_rationale",
                    "involved_party",
                    "rag_reference_used",
                    "page_reference",
                    "obligation_owner",
                    "recommended_action",
                    "proposed_redline",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["analyses"],
    "additionalProperties": False,
}


def _extract_text_content(content: Any) -> str:
    """Extract text blocks from LangChain/NVIDIA content without JSON-encoding the blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                block_type = str(block.get("type", "")).lower()
                text = block.get("text") or block.get("output_text")
                if isinstance(text, str) and (not block_type or block_type in {"text", "output_text"}):
                    parts.append(text)
        return "\n".join(part for part in parts if part.strip())
    if isinstance(content, dict):
        text = content.get("text") or content.get("output_text")
        if isinstance(text, str):
            return text
    return ""


def robust_json_harvester(raw_text: Any) -> List[Dict[str, Any]]:
    """Read JSON returned as text, parsed dictionaries, or LangChain content blocks."""
    parsed: Any = None

    if isinstance(raw_text, dict):
        parsed = raw_text
    elif isinstance(raw_text, list):
        # A list of clause-analysis objects is already parsed. A list of content
        # blocks is handled as text below instead of being mistaken for analyses.
        if raw_text and all(isinstance(item, dict) and "clause_type" in item for item in raw_text):
            return raw_text
        text = _extract_text_content(raw_text)
    else:
        text = _extract_text_content(raw_text)

    if parsed is not None:
        if isinstance(parsed, dict):
            for key in ("analyses", "clauses", "results", "items"):
                value = parsed.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
            if "clause_type" in parsed and "extracted_text" in parsed:
                return [parsed]
            return []
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]

    if not text:
        return []
    md_match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if md_match:
        text = md_match.group(1)

    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character not in "[{":
            continue
        try:
            candidate, _ = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, list):
            return [item for item in candidate if isinstance(item, dict)]
        if isinstance(candidate, dict):
            for key in ("analyses", "clauses", "results", "items"):
                value = candidate.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
            if "clause_type" in candidate and "extracted_text" in candidate:
                return [candidate]
    return []


class LLMConfigurationError(RuntimeError):
    """The active provider configuration could not be loaded or is incomplete."""


class LLMProviderInvocationError(RuntimeError):
    """A provider/network/auth/quota failure; it must not trigger per-clause retries."""


class LLMStructuredOutputError(RuntimeError):
    """The model responded, but its output did not match the expected clause schema."""


def sanitize_provider_error(exc: Exception, api_key: str = "") -> str:
    """Return useful provider diagnostics without leaking credentials."""
    detail = str(exc or "").strip()
    if api_key:
        detail = detail.replace(api_key, "[REDACTED]")
    detail = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[REDACTED]", detail)
    detail = re.sub(r"(?i)nvapi-[A-Za-z0-9_-]{12,}", "[REDACTED]", detail)
    detail = re.sub(r"(?i)gsk_[A-Za-z0-9_-]{12,}", "[REDACTED]", detail)
    detail = re.sub(r"(?i)sk-[A-Za-z0-9_-]{20,}", "[REDACTED]", detail)
    detail = re.sub(
        r"(?i)(api[_ -]?key|authorization|access[_ -]?token|refresh[_ -]?token|secret|password)\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED]",
        detail,
    )
    detail = re.sub(r"(?i)bearer\s+[A-Za-z0-9._~-]{16,}", "Bearer [REDACTED]", detail)
    detail = " ".join(detail.split())
    return detail[:360] or type(exc).__name__


def normalize_risk_level(value: Any, fallback: Any = "MEDIUM") -> str:
    """Normalize model/taxonomy risk labels to the database's canonical values."""
    def classify(candidate: Any) -> str | None:
        normalized = re.sub(r"[^A-Z]+", " ", str(candidate or "").upper()).strip()
        if re.search(r"\b(HIGH|CRITICAL|SEVERE|EXTREME)\b", normalized):
            return "HIGH"
        if re.search(r"\b(MEDIUM|MODERATE|ELEVATED)\b", normalized):
            return "MEDIUM"
        if re.search(r"\b(LOW|MINOR|ROUTINE)\b", normalized):
            return "LOW"
        return None

    return classify(value) or classify(fallback) or "MEDIUM"


class LegalReasoningService:
    def evaluate_risk_and_reasoning(
        self,
        normalized_clauses: List[Dict[str, Any]],
        business_unit: str = "Procurement",
        user_role: str = "Compliance Officer",
    ) -> List[Dict[str, Any]]:
        if not normalized_clauses:
            return []

        try:
            config = get_llm_config(business_unit)
        except Exception as exc:
            raise LLMConfigurationError(
                f"Could not load the active provider configuration for '{business_unit}' "
                f"({type(exc).__name__}). Check the saved provider key and the backend "
                "LLM_CONFIG_ENCRYPTION_KEY/JWT_SECRET encryption configuration."
            ) from exc

        api_key = (config.get("api_key") or "").strip()
        selected_llm = (config.get("llm_model") or "").strip()
        provider = (config.get("provider") or "").strip()

        clauses_context = []
        for idx, c in enumerate(normalized_clauses, start=1):
            clauses_context.append({
                "item_index": idx,
                "clause_type": c.get("clause_type", "General Provision"),
                "extracted_text": c.get("extracted_text", ""),
                "page_reference": str(c.get("page_reference", "1")),
                "matched_reference_id": c.get("rag_reference_used", "MISSING-POLICY"),
                "retrieved_policy_rule": c.get("matched_policy_text", "Standard enterprise terms."),
                "baseline_taxonomy_risk": c.get("taxonomy_risk", "MEDIUM"),
                "retrieval_score": float(c.get("confidence_score", 0.50))
            })

        prompt = f"""
You are Senior Legal Counsel at Tata Group evaluating contractual clauses for '{business_unit}'.
Evaluate risks strictly based on the provided Knowledge Base rules and risk taxonomy guidelines.

CONTRACT CLAUSES & RETRIEVED POLICIES:
{json.dumps(clauses_context, indent=2)}

INSTRUCTIONS:
1. If 'matched_reference_id' is 'MISSING-POLICY':
   - Classify 'risk_level' as "HIGH".
   - In 'risk_rationale': "Missing Policy: No approved corporate policy covers this clause (retrieval score < 20%). Represents an unmapped legal exposure."
   - In 'proposed_redline': Provide a compliant enterprise replacement clause.
2. Otherwise, evaluate the clause against 'retrieved_policy_rule' taking into account 'baseline_taxonomy_risk':
   - "HIGH": Unlimited liability, uncapped customer indemnity, late payment interest > 18% annual, multi-year lock-in without convenience termination, foreign governing law/venue.
   - "MEDIUM": Exclusivity restrictions, non-standard confidentiality survival (>5 years), liability caps > 1x ACV without GC approval.
   - "LOW": Standard reciprocal terms, standard SLAs, insurance baselines, or mutual non-solicitation fully compliant with policy.
3. In 'risk_rationale', write 2 sentences explaining why the clause passes or violates the policy, citing 'matched_reference_id'.
4. CRITICAL: Maintain the exact 'matched_reference_id' in 'rag_reference_used'.
5. Set 'confidence_score' to the exact numeric value from 'retrieval_score'.
6. In 'proposed_redline': If HIGH or MEDIUM, write a redline amending the clause into full compliance. If LOW, set to null.

Return exactly one JSON object with an "analyses" array containing exactly one output object for every input clause.
The analyses array must preserve input order. Do not omit a clause, even when its policy is missing.
Each object must contain all required fields:
["clause_type", "extracted_text", "confidence_score", "risk_level", "risk_rationale", "involved_party", "rag_reference_used", "page_reference", "obligation_owner", "recommended_action", "proposed_redline"].
Use null for proposed_redline only when the risk level is LOW. Return no commentary or markdown.
"""

        if not api_key or not selected_llm or not provider:
            source = config.get("config_source") or (
                "GCP Gemini fallback" if config.get("is_environment_fallback") else "Admin override"
            )
            missing = [
                name for name, value in (
                    ("provider", provider),
                    ("model", selected_llm),
                    ("API key", api_key),
                ) if not value
            ]
            raise LLMConfigurationError(
                f"The effective {source} configuration for '{business_unit}' is incomplete: "
                f"missing {', '.join(missing)}. The document reasoning provider is separate "
                "from the Gemini embedding credential."
            )

        try:
            if provider.lower() == "nvidia":
                # Hosted NVIDIA Nemotron endpoints may reject LangChain's
                # with_structured_output adapter: its fallback chain sends the
                # legacy guided_json field, which this endpoint does not accept.
                # Use the OpenAI-compatible chat-completions path with the strict
                # JSON contract already included in the prompt, then validate the
                # response locally before any clause is persisted.
                # Bound batch calls, and give single-clause fallback calls a
                # shorter deadline so a large agreement cannot remain stuck for
                # many minutes after an empty or truncated batch response.
                is_single_clause = len(normalized_clauses) == 1
                response_text = invoke_nvidia_chat_completion(
                    selected_llm,
                    api_key,
                    prompt,
                    max_tokens=2048 if is_single_clause else min(8192, 2048 * len(normalized_clauses)),
                    timeout_seconds=30 if is_single_clause else 75,
                )
                parsed = robust_json_harvester(response_text)
            else:
                response = create_chat_model(provider, selected_llm, api_key).invoke(prompt)
                parsed = robust_json_harvester(
                    getattr(response, "content", response)
                )
        except Exception as exc:
            safe_detail = sanitize_provider_error(exc, api_key)
            print(
                f"[WARN] LLM provider request failed "
                f"(provider={provider}, model={selected_llm}, error_type={type(exc).__name__}, "
                f"detail={safe_detail})."
            )
            raise LLMProviderInvocationError(
                f"{provider} model '{selected_llm}' request failed: {safe_detail}"
            ) from exc
        valid = [
            item for item in parsed
            if isinstance(item, dict) and "clause_type" in item and "extracted_text" in item
        ]
        if len(valid) != len(normalized_clauses):
            raise LLMStructuredOutputError(
                f"The configured {provider} model returned {len(valid)} valid clause analyses "
                f"for {len(normalized_clauses)} input clauses. The request reached the provider, "
                "but its response did not match the required JSON schema. "
                f"Parsed top-level objects: {len(parsed)}."
            )

        results = []
        for source, analysis in zip(normalized_clauses, valid):
            reference = source.get("rag_reference_used") or "MISSING-POLICY"
            rationale = str(analysis.get("risk_rationale") or "").strip()
            if reference.casefold() not in rationale.casefold():
                rationale = f"{rationale}\nPolicy citation: {reference}.".strip()
            normalized_risk = normalize_risk_level(
                analysis.get("risk_level"),
                source.get("taxonomy_risk", "MEDIUM"),
            )
            if reference.casefold() == "missing-policy":
                # A clause with no approved policy mapping always needs legal review,
                # even if the model returns an erroneously low rating.
                normalized_risk = "HIGH"
            results.append({
                **source,
                **analysis,
                "extracted_text": source["extracted_text"],
                "confidence_score": float(source.get("confidence_score", 0.50)),
                "rag_reference_used": reference,
                "page_reference": str(source.get("page_reference", "1")),
                "risk_level": normalized_risk,
                "risk_rationale": rationale,
            })
        return results