import os
import re
import json
import base64
import io
import logging
import tempfile
import time
import numpy as np
import fitz  # PyMuPDF
from typing import Callable, TypedDict
from langgraph.graph import END, StateGraph
from sqlalchemy.orm import Session

from backend.database import SessionLocal
from backend.models import DocumentModel, DocumentPageModel, ClauseModel, PipelineEventModel
from backend.services.rag_service import MIN_POLICY_RELEVANCE_SCORE, RAGKnowledgeService
from backend.document_pipeline.normalization.normalization_service import ClauseNormalizationService
from backend.document_pipeline.clause_extraction.reasoning_service import (
    LegalReasoningService,
    LLMConfigurationError,
    LLMProviderInvocationError,
    LLMStructuredOutputError,
    normalize_risk_level,
    sanitize_provider_error,
)

logger = logging.getLogger(__name__)

class DocumentPipelineState(TypedDict, total=False):
    job_id: str
    filename: str
    file_path: str
    user_email: str
    user_role: str
    business_unit: str
    db: Session
    rag_service: RAGKnowledgeService
    normalization_service: ClauseNormalizationService
    reasoning_service: LegalReasoningService
    pages_data: list
    overall_confidence: float
    pages_count: int
    structured_chunks: list
    enriched_candidates: list
    final_clauses: list
    persisted_clause_count: int

def publish_pipeline_event(
    db: Session,
    job_id: str,
    stage: int,
    step_name: str,
    progress: int,
    message: str,
    payload: dict = None,
):
    db.add(PipelineEventModel(
        job_id=job_id,
        stage=stage,
        step=step_name,
        progress=progress,
        message=message,
        payload=json.dumps(payload or {}),
    ))
    db.commit()

def calculate_deterministic_page_ocr_confidence(text: str, file_extension: str, is_scanned: bool = False) -> float:
    """
    Deterministically calculates extraction confidence based on file type and text quality.
    Native digital formats (TXT, DOCX) receive 99.5-99.9% confidence.
    Digital PDFs start at 98.5%, while Scanned Images/PDFs are evaluated on character noise ratio.
    """
    if not text or len(text.strip()) < 10:
        return 50.0
        
    ext = file_extension.lower()
    
    # 1. Native Digital Formats
    if ext in ['.txt', '.csv']:
        return 99.9
    elif ext in ['.docx', '.doc']:
        return 99.5
        
    # 2. Heuristic Noise Calculation for PDFs and Images
    clean_chars = [c for c in text if not c.isspace()]
    if not clean_chars:
        return 50.0
        
    total_chars = len(clean_chars)
    alnum_chars = sum(1 for c in clean_chars if c.isalnum())
    alnum_ratio = alnum_chars / total_chars
    allowed_punct = sum(1 for c in clean_chars if c in '.,;:()[]"\'%-/&$#@§')
    noise_ratio = (total_chars - (alnum_chars + allowed_punct)) / total_chars
    
    words = text.strip().split()
    avg_word_len = sum(len(w) for w in words) / max(len(words), 1)
    
    # 3. Format-specific Baseline Adjustments
    if ext == '.pdf' and not is_scanned:
        # Digital PDFs are highly accurate but can have minor encoding artifacts
        score = 98.5 - (noise_ratio * 25.0)
    else:
        # Scanned Image formats (.png, .jpg) or Scanned PDFs
        score = (alnum_ratio * 85.0) + 15.0 - (noise_ratio * 40.0)
        
    # Penalty for completely garbled word lengths (indicates poor OCR block recognition)
    if avg_word_len < 2.5 or avg_word_len > 15.0:
        score -= 5.0
        
    return round(min(99.9, max(50.0, score)), 2)

def extract_text_and_confidence_all_pages(file_path: str, filename: str) -> tuple[list, float]:
    pages_data = []
    ext = os.path.splitext(filename)[1].lower()

    if ext == ".pdf":
        import pytesseract
        from PIL import Image

        with fitz.open(file_path) as pdf_doc:
            for page_idx, page in enumerate(pdf_doc):
                page_text = page.get_text("text").strip()
                is_scanned = len(page_text) < 20
                if is_scanned:
                    pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                    image = Image.open(io.BytesIO(pixmap.tobytes("png")))
                    page_text = pytesseract.image_to_string(image).strip()
                # Blank separators are common in scanned agreements. Preserve
                # original page numbers but do not fail the whole PDF for one blank page.
                if not page_text:
                    logger.info("Skipping blank/unreadable PDF page %s during OCR.", page_idx + 1)
                    continue
                pages_data.append({
                    "page": page_idx + 1,
                    "text": page_text,
                    "confidence": calculate_deterministic_page_ocr_confidence(
                        page_text, ext, is_scanned
                    ),
                })
    elif ext == ".docx":
        import docx

        from docx.text.paragraph import Paragraph
        from docx.table import Table

        document = docx.Document(file_path)
        blocks = []
        # Preserve paragraph/table order as it appears in the DOCX body.
        for child in document.element.body.iterchildren():
            if child.tag.endswith("}p"):
                value = Paragraph(child, document).text.strip()
                if value:
                    blocks.append(value)
            elif child.tag.endswith("}tbl"):
                table = Table(child, document)
                for row in table.rows:
                    value = " | ".join(cell.text.strip() for cell in row.cells).strip()
                    if value:
                        blocks.append(value)
        # Header and footer content can include document identifiers and
        # execution information relevant to the review.
        for section_index, section in enumerate(document.sections, start=1):
            for label, part in (("Header", section.header), ("Footer", section.footer)):
                values = [p.text.strip() for p in part.paragraphs if p.text.strip()]
                if values:
                    blocks.append(f"[Section {section_index} {label}] " + " | ".join(values))
        content = "\n".join(blocks).strip()
        if not content:
            raise RuntimeError("No readable text was found in the DOCX document.")
        pages_data = [{
            "page": 1,
            "text": content,
            "confidence": calculate_deterministic_page_ocr_confidence(content, ext),
        }]
    elif ext in {".txt", ".csv"}:
        try:
            with open(file_path, "r", encoding="utf-8-sig") as source:
                content = source.read().strip()
        except UnicodeDecodeError:
            # Many legacy contract exports are Windows-1252/Latin-1.
            with open(file_path, "r", encoding="cp1252", errors="replace") as source:
                content = source.read().strip()
        if not content:
            raise RuntimeError("The uploaded document contains no readable text.")
        pages_data = [{
            "page": 1,
            "text": content,
            "confidence": calculate_deterministic_page_ocr_confidence(content, ext),
        }]
    elif ext in {".png", ".jpg", ".jpeg"}:
        import pytesseract
        from PIL import Image

        with Image.open(file_path) as image:
            content = pytesseract.image_to_string(image).strip()
        if not content:
            raise RuntimeError("OCR did not find readable text in the uploaded image.")
        pages_data = [{
            "page": 1,
            "text": content,
            "confidence": calculate_deterministic_page_ocr_confidence(content, ext, is_scanned=True),
        }]
    else:
        raise ValueError(f"Unsupported document type: {ext or 'unknown'}")

    if not pages_data:
        raise RuntimeError("The uploaded document contains no readable pages.")
    avg_confidence = round(float(np.mean([page["confidence"] for page in pages_data])), 2)
    return pages_data, avg_confidence

def segment_page_clauses_granular(
    pages_data: list,
    chunk_size: int = 900,
    chunk_overlap: int = 120,
) -> list:
    if chunk_size < 1 or chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_size must be positive and chunk_overlap must be smaller than chunk_size.")

    page_ranges = []
    document_parts = []
    offset = 0
    for page in pages_data:
        text = (page.get("text") or "").strip()
        if not text:
            continue
        if document_parts:
            document_parts.append("\n\n")
            offset += 2
        start = offset
        document_parts.append(text)
        offset += len(text)
        page_ranges.append((start, offset, page.get("page", 1)))

    document_text = "".join(document_parts)
    if not document_text:
        return []

    heading_pattern = re.compile(
        r"(?im)^[ \t]*(?P<header>(?:"
        # Require numbering punctuation or a multi-level clause number;
        # "30 days after receipt" must stay part of its surrounding clause.
        r"(?:\d{1,3}(?:\.\d{1,3}){1,4}|\d{1,3}[.)])[ \t]+[^\n]{1,100}"
        r"|(?:ARTICLE|SECTION|SCHEDULE|ANNEX(?:URE)?|EXHIBIT|APPENDIX)"
        r"[ \t]+[A-Z0-9IVX.-]+(?:[ \t:.-]+[^\n]{0,100})?"
        r"|WHEREAS\b[^\n]*"
        r"))[ \t]*$"
    )
    headings = list(heading_pattern.finditer(document_text))
    section_bounds = []
    if headings:
        if headings[0].start() > 0 and document_text[:headings[0].start()].strip():
            section_bounds.append((0, headings[0].start(), "Document introduction"))
        for index, heading in enumerate(headings):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(document_text)
            section_bounds.append((heading.start(), end, heading.group("header").strip()))
    else:
        section_bounds.append((0, len(document_text), "Document"))

    chunks = []
    for section_start, section_end, header in section_bounds:
        raw_section_text = document_text[section_start:section_end]
        leading_whitespace = len(raw_section_text) - len(raw_section_text.lstrip())
        section_start += leading_whitespace
        section_text = raw_section_text.strip()
        if not section_text:
            continue
        local_chunks = []
        cursor = 0
        while cursor < len(section_text):
            end = min(cursor + chunk_size, len(section_text))
            if end < len(section_text):
                minimum_break = cursor + max(1, chunk_size // 2)
                separators = ["\n\n", "\n", "; ", ". ", " "]
                candidates = [
                    section_text.rfind(separator, minimum_break, end)
                    for separator in separators
                ]
                boundary = max(candidates)
                if boundary > cursor:
                    end = boundary + (2 if section_text[boundary:boundary + 2] in {"\n\n", "; ", ". "} else 1)
            chunk_text = section_text[cursor:end].strip()
            leading_chunk_whitespace = len(section_text[cursor:end]) - len(section_text[cursor:end].lstrip())
            if chunk_text:
                local_chunks.append((cursor + leading_chunk_whitespace, chunk_text))
            if end >= len(section_text):
                break
            next_cursor = max(cursor + 1, end - chunk_overlap)
            cursor = next_cursor

        for local_start, section_chunk_text in local_chunks:
            absolute_start = section_start + local_start
            absolute_end = min(section_end, absolute_start + len(section_chunk_text))
            page_numbers = [
                page_number
                for page_start, page_end, page_number in page_ranges
                if page_start < absolute_end and page_end > absolute_start
            ]
            text = section_chunk_text
            if header and header != "Document" and not text.startswith(header):
                text = f"{header}\n{text}"
            chunks.append({
                "header": header[:120],
                "text": text,
                "page": page_numbers[0] if page_numbers else 1,
                "page_end": page_numbers[-1] if page_numbers else 1,
            })
    return chunks

def rephrase_clause_for_policy_retrieval(header: str, text: str) -> str:
    return f"{header.strip()}\n{text.strip()}"[:1200]

def _latest_observed_node_context(
    db: Session,
    job_id: str,
    node_name: str,
    default_progress: int,
    default_message: str,
) -> tuple[int, str]:
    """Preserve the most recent sub-step progress for long-running nodes."""
    if node_name != "evaluate_clauses":
        return default_progress, default_message
    try:
        latest_event = (
            db.query(PipelineEventModel)
            .filter(PipelineEventModel.job_id == job_id)
            .order_by(PipelineEventModel.id.desc())
            .first()
        )
        if not latest_event or latest_event.step != "REASONING_EVALUATION":
            return default_progress, default_message
        payload = json.loads(latest_event.payload or "{}")
        if payload.get("langgraph_node") != node_name:
            return default_progress, default_message
        if payload.get("status") not in {"running", "failed", "completed"}:
            return default_progress, default_message
        return int(latest_event.progress or default_progress), str(
            latest_event.message or default_message
        )
    except Exception as exc:
        logger.debug(
            "Could not preserve latest progress for node %s (%s).",
            node_name,
            type(exc).__name__,
        )
        return default_progress, default_message


def _run_observed_node(
    state: dict,
    node_name: str,
    stage: int,
    step_name: str,
    progress: int,
    message: str,
    operation: Callable[[dict], dict],
) -> dict:
    db = state["db"]
    job_id = state["job_id"]
    publish_pipeline_event(
        db, job_id, stage, step_name, progress, message,
        {"langgraph_node": node_name, "status": "running"},
    )
    started_at = time.perf_counter()
    try:
        result = operation(state)
    except Exception as exc:
        duration_ms = round((time.perf_counter() - started_at) * 1000)
        event_progress, event_message = _latest_observed_node_context(
            db, job_id, node_name, progress, message
        )
        publish_pipeline_event(
            db, job_id, stage, step_name, event_progress, event_message,
            {
                "langgraph_node": node_name,
                "status": "failed",
                "duration_ms": duration_ms,
                "error_type": type(exc).__name__,
            },
        )
        raise

    duration_ms = round((time.perf_counter() - started_at) * 1000)
    item_count = next(
        (
            len(result[key])
            for key in ("pages_data", "structured_chunks", "enriched_candidates", "final_clauses")
            if isinstance(result.get(key), list)
        ),
        result.get("persisted_clause_count"),
    )
    payload = {
        "langgraph_node": node_name,
        "status": "completed",
        "duration_ms": duration_ms,
    }
    if item_count is not None:
        payload["item_count"] = item_count
    event_progress, event_message = _latest_observed_node_context(
        db, job_id, node_name, progress, message
    )
    publish_pipeline_event(
        db, job_id, stage, step_name, event_progress, event_message, payload
    )
    return result

def _extract_text_operation(state: dict) -> dict:
    pages_data, overall_confidence = extract_text_and_confidence_all_pages(
        state["file_path"], state["filename"]
    )
    db = state["db"]
    db.query(DocumentPageModel).filter(
        DocumentPageModel.job_id == state["job_id"]
    ).delete(synchronize_session=False)
    for page in pages_data:
        db.add(DocumentPageModel(
            job_id=state["job_id"],
            page_number=int(page.get("page", 1)),
            extracted_text=str(page.get("text", "")),
            ocr_confidence=float(page.get("confidence", 0.0)),
        ))
    doc = db.query(DocumentModel).filter(DocumentModel.job_id == state["job_id"]).first()
    if doc:
        doc.ocr_confidence = overall_confidence
        doc.pages = len(pages_data)
    db.commit()
    return {
        "pages_data": pages_data,
        "overall_confidence": overall_confidence,
        "pages_count": len(pages_data),
    }

def _segment_clauses_operation(state: dict) -> dict:
    return {"structured_chunks": segment_page_clauses_granular(state["pages_data"])}

def _retrieve_policies_operation(state: dict) -> dict:
    enriched_candidates = []
    similarity_floor = MIN_POLICY_RELEVANCE_SCORE

    for chunk in state["structured_chunks"]:
        # Front-matter metadata is not a contractual clause unless it contains
        # operative language. Avoid generating false MISSING-POLICY findings
        # for document titles, party descriptions and administrative metadata.
        if (
            str(chunk.get("header", "")).strip().casefold() == "document introduction"
            and not re.search(
                r"\\b(shall|must|undertake|agrees? to|is obligated to|will be liable|warrants?|covenants?)\\b",
                str(chunk.get("text", "")),
                re.IGNORECASE,
            )
        ):
            continue

        policy_query = rephrase_clause_for_policy_retrieval(chunk["header"], chunk["text"])
        candidates = state["rag_service"].semantic_search(policy_query, top_k=1)
        top_match = candidates[0] if candidates else {}
        score = float(top_match.get("score", 0.0))
        clause_text = chunk["text"].lower()

        if not top_match or score < similarity_floor:
            reference_id = "MISSING-POLICY"
            clause_type = chunk["header"]
            policy_rule = (
                "No approved policy chunk met the hybrid retrieval relevance threshold (48%). "
                "Treat as unmapped legal exposure and route for legal review."
            )
            guidelines = "Clause represents an unmapped risk exposure. Requires explicit legal review and policy drafting."
            risk_level = "HIGH"
            final_score = max(0.08, score)
        else:
            reference_id = top_match.get("ref", "CLS-GEN-020")
            clause_type = top_match.get("clause_type") or chunk["header"]
            policy_rule = (
                top_match.get("matched_chunk_text")
                or top_match.get("policy_text")
                or top_match.get("text", "")
            )
            guidelines = top_match.get("guidelines", "")
            final_score = score
            risk_level = top_match.get("risk_level", "LOW")
            if any(
                keyword in clause_text
                for keyword in (
                    "unlimited", "without any cap", "penalty of 5%", "may not terminate",
                    "laws of the state of new york",
                )
            ):
                risk_level = "HIGH"
            elif any(
                keyword in clause_text
                for keyword in ("exclusive", "ten (10) years", "4 times the fees", "four (4) times")
            ):
                risk_level = "MEDIUM"

        enriched_candidates.append({
            "clause_type": clause_type,
            "extracted_text": chunk["text"],
            "rag_reference_used": reference_id,
            "matched_policy_text": policy_rule,
            "handling_guidelines": guidelines,
            "taxonomy_risk": risk_level,
            "page_reference": (
                str(chunk.get("page", 1))
                if chunk.get("page") == chunk.get("page_end", chunk.get("page", 1))
                else f"{chunk.get('page', 1)}-{chunk.get('page_end')}"
            ),
            "confidence_score": round(final_score, 2),
        })

    return {"enriched_candidates": enriched_candidates}

def _evaluate_clauses_operation(state: dict) -> dict:
    normalized = state["normalization_service"].normalize_clauses(state["enriched_candidates"])
    final_clauses = []
    # Larger bounded batches reduce the number of remote NIM round-trips.
    # Individual fallback calls have a shorter provider timeout.
    batch_size = 6
    for start in range(0, len(normalized), batch_size):
        batch = normalized[start:start + batch_size]
        try:
            evaluated = state["reasoning_service"].evaluate_risk_and_reasoning(
                batch,
                business_unit=state["business_unit"],
                user_role=state["user_role"],
            )
        except LLMProviderInvocationError:
            # Authentication, quota, model-ID and network errors must fail fast.
            # Retrying the same provider once per clause only multiplies the delay
            # and quota consumption without changing the cause.
            raise
        except LLMStructuredOutputError as exc:
            logger.warning(
                "Batched reasoning returned invalid clause JSON; retrying clauses individually "
                "(batch_start=%s, batch_size=%s, reason=%s).",
                start + 1,
                len(batch),
                str(exc)[:240],
            )
            evaluated = []

        if len(evaluated) != len(batch):
            evaluated = []
            for clause_index, clause in enumerate(batch, start=start + 1):
                try:
                    single_result = state["reasoning_service"].evaluate_risk_and_reasoning(
                        [clause],
                        business_unit=state["business_unit"],
                        user_role=state["user_role"],
                    )
                except LLMProviderInvocationError:
                    raise
                except LLMStructuredOutputError as exc:
                    raise LLMStructuredOutputError(
                        f"The provider returned invalid JSON for clause {clause_index}: {exc}"
                    ) from exc
                if len(single_result) != 1:
                    raise LLMStructuredOutputError(
                        f"The analysis provider returned no complete result for clause {clause_index}."
                    )
                evaluated.extend(single_result)
        final_clauses.extend(evaluated)
        if state.get("db") is not None and state.get("job_id"):
            completed = min(start + len(batch), len(normalized))
            progress = 80 + round(14 * completed / max(len(normalized), 1))
            publish_pipeline_event(
                state["db"],
                state["job_id"],
                4,
                "REASONING_EVALUATION",
                progress,
                f"Evaluated {completed} of {len(normalized)} clause sections.",
                {
                    "langgraph_node": "evaluate_clauses",
                    "status": "running",
                    "completed_clauses": completed,
                    "total_clauses": len(normalized),
                },
            )
    return {"final_clauses": final_clauses}

def _persist_results_operation(state: dict) -> dict:
    db = state["db"]
    final_clauses = []
    for source_clause in state["final_clauses"]:
        clause = dict(source_clause)
        policy_reference = str(clause.get("rag_reference_used") or "").strip()
        clause["risk_level"] = normalize_risk_level(
            clause.get("risk_level"),
            clause.get("taxonomy_risk", "MEDIUM"),
        )
        if policy_reference.casefold() == "missing-policy":
            clause["risk_level"] = "HIGH"
        final_clauses.append(clause)

    doc = db.query(DocumentModel).filter(DocumentModel.job_id == state["job_id"]).first()
    requires_manual_review = any(
        clause["risk_level"] == "HIGH" for clause in final_clauses
    )
    if doc:
        doc.ocr_confidence = state["overall_confidence"]
        doc.pages = state["pages_count"]
        doc.entities_detected = len(final_clauses) * 4
        doc.requires_manual_review = requires_manual_review
        if requires_manual_review:
            doc.review_priority = "HIGH"

    for clause in final_clauses:
        db.add(ClauseModel(
            job_id=state["job_id"],
            clause_type=clause.get("clause_type", "General Provision"),
            extracted_text=clause.get("extracted_text", ""),
            confidence_score=float(clause.get("confidence_score", 0.50)),
            risk_level=clause.get("risk_level", "LOW"),
            risk_rationale=clause.get("risk_rationale", "Evaluated against corporate policy standards."),
            involved_party=clause.get("involved_party", "Tata Group & Counterparty"),
            rag_reference_used=clause.get("rag_reference_used") or "MISSING-POLICY",
            page_reference=str(clause.get("page_reference", "1")),
            obligation_owner=clause.get("obligation_owner", "Legal & Procurement Desk"),
            recommended_action=clause.get("recommended_action", "Review"),
            proposed_redline=clause.get("proposed_redline"),
        ))

    db.commit()
    return {"persisted_clause_count": len(final_clauses)}

def _extract_text_node(state: dict) -> dict:
    return _run_observed_node(
        state, "extract_text", 1, "OCR_SCANNING", 20,
        "Extracting text and calculating page OCR scores.", _extract_text_operation,
    )

def _segment_clauses_node(state: dict) -> dict:
    return _run_observed_node(
        state, "segment_clauses", 2, "PARSING_CHUNKING", 40,
        f"Chunking sub-clauses across {state['pages_count']} pages.", _segment_clauses_operation,
    )

def _retrieve_policies_node(state: dict) -> dict:
    return _run_observed_node(
        state, "retrieve_policies", 3, "VECTOR_QUERYING", 60,
        "Retrieving policy citations from the configured knowledge base.", _retrieve_policies_operation,
    )

def _evaluate_clauses_node(state: dict) -> dict:
    return _run_observed_node(
        state, "evaluate_clauses", 4, "REASONING_EVALUATION", 80,
        "Running legal reasoning and risk classification.", _evaluate_clauses_operation,
    )

def _persist_results_node(state: dict) -> dict:
    return _run_observed_node(
        state, "persist_results", 5, "FINALIZING_REPORT", 95,
        "Committing analysis results to the database.", _persist_results_operation,
    )

_legal_pipeline = StateGraph(DocumentPipelineState)
_legal_pipeline.add_node("extract_text", _extract_text_node)
_legal_pipeline.add_node("segment_clauses", _segment_clauses_node)
_legal_pipeline.add_node("retrieve_policies", _retrieve_policies_node)
_legal_pipeline.add_node("evaluate_clauses", _evaluate_clauses_node)
_legal_pipeline.add_node("persist_results", _persist_results_node)
_legal_pipeline.set_entry_point("extract_text")
_legal_pipeline.add_edge("extract_text", "segment_clauses")
_legal_pipeline.add_edge("segment_clauses", "retrieve_policies")
_legal_pipeline.add_edge("retrieve_policies", "evaluate_clauses")
_legal_pipeline.add_edge("evaluate_clauses", "persist_results")
_legal_pipeline.add_edge("persist_results", END)
legal_pipeline_graph = _legal_pipeline.compile()

def _flag_failed_analysis_for_manual_review(db: Session, job_id: str) -> None:
    """Route documents with failed automated legal reasoning to a human reviewer."""
    doc = db.query(DocumentModel).filter(DocumentModel.job_id == job_id).first()
    if not doc:
        return
    doc.requires_manual_review = True
    doc.review_priority = "HIGH"
    db.commit()


def process_document(
    job_id: str,
    file_data_base64: str = "",
    filename: str = "",
    user_email: str = "",
    user_role: str = "Compliance Officer",
    business_unit: str = "Procurement",
):
    effective_job_id = job_id
    db: Session = SessionLocal()
    temp_path = os.path.join(
        tempfile.gettempdir(),
        f"{effective_job_id}_{os.path.basename(filename)}",
    )

    try:
        print(f"Initializing legal document pipeline for job {effective_job_id}.")
        with open(temp_path, "wb") as f:
            f.write(base64.b64decode(file_data_base64))

        initial_state = {
            "job_id": effective_job_id,
            "filename": filename,
            "file_path": temp_path,
            "user_email": user_email,
            "user_role": user_role,
            "business_unit": business_unit,
            "db": db,
            "rag_service": RAGKnowledgeService(),
            "normalization_service": ClauseNormalizationService(),
            "reasoning_service": LegalReasoningService(),
        }
        result = legal_pipeline_graph.invoke(
            initial_state,
            config={
                "run_name": "legal-document-analysis",
                "tags": ["legal-document-analysis"],
                "metadata": {"job_id": effective_job_id},
            },
        )
        final_clauses = result.get("final_clauses", [])
        overall_confidence = result.get("overall_confidence", 0.0)
        pages_count = result.get("pages_count", 0)
        publish_pipeline_event(
            db,
            effective_job_id,
            5,
            "COMPLETED",
            100,
            "Analysis complete.",
            {
                "langgraph_run": "completed",
                "clauses_count": len(final_clauses),
                "ocr_confidence": overall_confidence,
                "pages": pages_count,
            },
        )
        print(f"Legal document pipeline completed for {effective_job_id}; clauses={len(final_clauses)}.")

    except Exception as e:
        db.rollback()
        latest_event = (
            db.query(PipelineEventModel)
            .filter(PipelineEventModel.job_id == effective_job_id)
            .order_by(PipelineEventModel.id.desc())
            .first()
        )
        failed_stage = latest_event.step if latest_event else "UNKNOWN"
        safe_error_message = sanitize_provider_error(e)
        logger.error(
            "Document pipeline failed (job_id=%s, stage=%s, error_type=%s, detail=%s).",
            effective_job_id,
            failed_stage,
            type(e).__name__,
            safe_error_message,
        )
        if failed_stage == "REASONING_EVALUATION":
            # A document whose automated legal reasoning failed must not remain
            # unflagged; route it to human review without inventing a risk rating.
            try:
                _flag_failed_analysis_for_manual_review(db, effective_job_id)
            except Exception as flag_error:
                db.rollback()
                print(
                    "Could not flag failed analysis for manual review "
                    f"({type(flag_error).__name__})."
                )
            user_message = (
                f"Clause analysis failed ({type(e).__name__}): {safe_error_message}. "
                "Check Admin > LLM & Key Settings and the active provider configuration."
            )
        else:
            user_message = (
                f"Document processing failed ({type(e).__name__}): {safe_error_message}. "
                "Check the audit history or contact your administrator."
            )
        try:
            publish_pipeline_event(
                db,
                effective_job_id,
                5,
                "FAILED",
                100,
                user_message,
                {
                    "langgraph_run": "failed",
                    "error_type": type(e).__name__,
                    "error_message": safe_error_message,
                    "failed_stage": failed_stage,
                },
            )
        except Exception as event_error:
            print(f"Could not persist pipeline failure status ({type(event_error).__name__}).")
        print(f"Document processing failed during {failed_stage} ({type(e).__name__}).")
        raise
    finally:
        db.close()
        if os.path.exists(temp_path):
            os.remove(temp_path)
