import asyncio
import io
import json
import re
import numpy as np
from types import SimpleNamespace

import docx
import fitz
import pytest
from fastapi import HTTPException, UploadFile
from qdrant_client.models import Distance, VectorParams

from backend.api.v1 import documents as documents_api
from backend.api.v1.monitoring import get_pipeline_observability
from backend.document_pipeline.legal_graph import legal_pipeline_graph
from backend.document_pipeline.workers import document_worker
from backend.document_pipeline.workers.document_worker import (
    extract_text_and_confidence_all_pages,
    segment_page_clauses_granular,
)
from backend.services.rag_service import DEFAULT_QDRANT_COLLECTION, RAGKnowledgeService
from backend.document_pipeline.clause_extraction.reasoning_service import (
    LLMStructuredOutputError,
    LegalReasoningService,
    robust_json_harvester,
    sanitize_provider_error,
)
from backend.document_pipeline.clause_extraction import reasoning_service as reasoning_service_module


class FakeQdrant:
    def __init__(self):
        self.collection_names = set()
        self.points = {}

    def get_collections(self):
        return SimpleNamespace(
            collections=[
                SimpleNamespace(name=name) for name in self.collection_names
            ]
        )

    def create_collection(self, collection_name, vectors_config):
        assert vectors_config.size == 384
        self.collection_names.add(collection_name)

    def get_collection(self, collection_name):
        assert collection_name in self.collection_names
        return SimpleNamespace(
            config=SimpleNamespace(
                params=SimpleNamespace(
                    vectors=VectorParams(size=384, distance=Distance.COSINE)
                )
            )
        )

    def upsert(self, collection_name, points, wait):
        assert collection_name in self.collection_names
        assert wait is True
        self.points.update({str(point.id): point for point in points})

    def delete(self, collection_name, points_selector, wait):
        assert collection_name in self.collection_names
        assert wait is True
        self.last_delete_filter = points_selector
        return SimpleNamespace(operation_id=1)



def test_static_policy_files_load_structured_references():
    service = object.__new__(RAGKnowledgeService)

    policies = service._load_static_policy_records()

    assert policies
    assert all(policy["reference_id"] and policy["guidance"] for policy in policies)
    assert all(len(policy["id"]) == 36 for policy in policies)


def test_qdrant_sync_creates_collection_and_upserts_idempotently(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.collection_name = "test-legal-policies"
    service.vector_dim = 384
    service.qdrant_configured = True
    service.qdrant = FakeQdrant()
    policy = {
        "id": "policy-id",
        "reference_id": "POLICY-001",
        "title": "Liability cap",
        "category": "Liability",
        "jurisdiction": "Global",
        "risk_level": "MEDIUM",
        "guidance": "Cap liability at an agreed amount.",
        "source_file": "approved.txt",
        "search_text": "Liability cap",
        "guidelines": "Review exceptions.",
    }
    monkeypatch.setattr(service, "_load_knowledge_records", lambda: [policy])
    monkeypatch.setattr(
        service,
        "_get_embeddings",
        lambda texts: [[0.1] * 384 for _ in texts],
    )

    first_sync = service.sync_knowledge_base_to_qdrant()
    first_ids = set(service.qdrant.points)
    second_sync = service.sync_knowledge_base_to_qdrant()

    assert first_sync["upserted_points"] == 1
    assert first_sync["embedding_model"] == "sentence-transformers/all-MiniLM-L6-v2"
    assert first_sync["embedding_dimension"] == 384
    assert first_sync["collection"] == "test-legal-policies"
    assert second_sync["upserted_points"] == 1
    assert first_ids == set(service.qdrant.points)
    assert service.qdrant.points[next(iter(first_ids))].payload["ref"] == "POLICY-001"


def test_local_minilm_embedding_model_returns_normalized_384d_vectors(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.vector_dim = 384
    service.embedding_model_name = "sentence-transformers/all-MiniLM-L6-v2"
    service.embedding_device = "cpu"
    captured = {}

    class FakeModel:
        def encode(self, texts, **kwargs):
            captured["texts"] = texts
            captured["kwargs"] = kwargs
            return np.ones((len(texts), 384), dtype=np.float32)

    monkeypatch.setattr(
        "backend.services.rag_service._load_local_embedding_model",
        lambda model_name, device: (
            captured.update({"model_name": model_name, "device": device}) or FakeModel()
        ),
    )

    embeddings = service._get_embeddings(["liability cap", "data retention"])

    assert captured["model_name"] == "sentence-transformers/all-MiniLM-L6-v2"
    assert captured["device"] == "cpu"
    assert captured["kwargs"]["normalize_embeddings"] is True
    assert captured["kwargs"]["show_progress_bar"] is False
    assert len(embeddings) == 2
    assert all(len(vector) == 384 for vector in embeddings)


def test_local_embedding_validation_rejects_wrong_vector_dimension():
    service = object.__new__(RAGKnowledgeService)
    service.vector_dim = 384

    with pytest.raises(ValueError, match="expected 384"):
        service._fit_vector([0.1] * 768)



def test_lexical_fallback_retrieves_policy_without_qdrant(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.vector_dim = 384
    service.qdrant_configured = False
    service.qdrant = None
    policy = {
        "id": "policy-id",
        "reference_id": "POLICY-LIAB-001",
        "title": "Vendor liability cap",
        "category": "Liability",
        "jurisdiction": "Global",
        "risk_level": "HIGH",
        "guidance": "Cap the vendor's liability at one hundred percent of annual fees.",
        "source_file": "liability.txt",
        "search_text": "Vendor liability cap and indemnity limits.",
        "guidelines": "Escalate exceptions.",
    }
    monkeypatch.setattr(service, "_load_knowledge_records", lambda: [policy])

    results = service.semantic_search("vendor liability cap")

    assert results
    assert results[0]["ref"] == "POLICY-LIAB-001"


def test_hybrid_search_uses_keyword_match_and_reranks_candidates(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.qdrant_configured = False
    service.qdrant = None
    policies = [
        {
            "id": "policy-retention",
            "reference_id": "POLICY-RETENTION",
            "title": "Data retention and deletion",
            "category": "Privacy",
            "jurisdiction": "Global",
            "risk_level": "HIGH",
            "guidance": "Delete customer data after the retention period.",
            "source_file": "privacy.txt",
            "search_text": "Data retention period customer deletion.",
            "guidelines": "Confirm deletion timelines.",
        },
        {
            "id": "policy-security",
            "reference_id": "POLICY-SECURITY",
            "title": "Information security",
            "category": "Security",
            "jurisdiction": "Global",
            "risk_level": "MEDIUM",
            "guidance": "Apply access controls and encryption.",
            "source_file": "security.txt",
            "search_text": "Information security controls and encryption.",
            "guidelines": "Review controls.",
        },
    ]
    monkeypatch.setattr(service, "_load_knowledge_records", lambda: policies)
    monkeypatch.setattr(service, "_get_embedding", lambda _query: [0.0] * 384)

    results = service.hybrid_search("data retention period and deletion", top_k=2)

    assert results[0]["ref"] == "POLICY-RETENTION"
    assert results[0]["search_method"] == "bm25"
    assert results[0]["keyword_score"] == 1.0
    assert results[0]["bm25_score"] > 0
    assert 0 <= results[0]["score"] <= 1
    assert results[0]["rerank_score"] > 0


def test_semantic_search_combines_keyword_and_vector_ranks(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.qdrant_configured = True
    service.collection_name = "test-policies"
    policies = [
        {
            "id": "policy-retention",
            "reference_id": "POLICY-RETENTION",
            "title": "Data retention and deletion",
            "category": "Privacy",
            "jurisdiction": "Global",
            "risk_level": "HIGH",
            "guidance": "Delete customer data after the retention period.",
            "source_file": "privacy.txt",
            "search_text": "Data retention period customer deletion.",
            "guidelines": "Confirm deletion timelines.",
        },
        {
            "id": "policy-security",
            "reference_id": "POLICY-SECURITY",
            "title": "Information security",
            "category": "Security",
            "jurisdiction": "Global",
            "risk_level": "MEDIUM",
            "guidance": "Apply access controls and encryption.",
            "source_file": "security.txt",
            "search_text": "Information security controls and encryption.",
            "guidelines": "Review controls.",
        },
    ]
    service.qdrant = SimpleNamespace(search=lambda **_kwargs: [
        SimpleNamespace(id="security-point", score=0.9, payload={
            "ref": "POLICY-SECURITY",
            "title": "Information security",
            "category": "Security",
        }),
        SimpleNamespace(id="retention-point", score=0.7, payload={
            "ref": "POLICY-RETENTION",
            "title": "Data retention and deletion",
            "category": "Privacy",
        }),
    ])
    monkeypatch.setattr(service, "_load_knowledge_records", lambda: policies)
    monkeypatch.setattr(service, "_get_embedding", lambda _query: [0.1] * 384)

    results = service.semantic_search("data retention period and deletion", top_k=2)

    assert results[0]["ref"] == "POLICY-RETENTION"
    assert results[0]["search_method"] == "hybrid"
    assert results[0]["semantic_score"] == 0.7
    assert results[0]["keyword_score"] > 0


def test_bm25_search_uses_context_aware_policy_chunks(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.qdrant_configured = False
    service.qdrant = None
    policy = {
        "id": "policy-long",
        "reference_id": "POLICY-SECURITY-RETENTION",
        "title": "General vendor policy",
        "category": "Security",
        "jurisdiction": "Global",
        "risk_level": "HIGH",
        "guidance": ("General vendor governance. " * 55)
            + "Vendor must notify Tata within 24 hours of a confirmed security incident "
            + "and preserve forensic evidence.",
        "source_file": "security.txt",
        "search_text": ("General vendor governance. " * 55)
            + "Vendor must notify Tata within 24 hours of a confirmed security incident "
            + "and preserve forensic evidence.",
        "guidelines": "Escalate security incidents.",
    }
    monkeypatch.setattr(service, "_load_knowledge_records", lambda: [policy])

    results = service.hybrid_search(
        "vendor notify Tata within 24 hours confirmed security incident",
        top_k=1,
    )

    assert results
    assert results[0]["ref"] == "POLICY-SECURITY-RETENTION"
    assert results[0]["search_method"] == "bm25"
    assert results[0]["chunk_count"] > 1
    assert "notify Tata within 24 hours" in results[0]["matched_chunk_text"]
    assert results[0]["score"] >= 0.48


def test_document_introduction_without_operational_terms_is_not_a_policy_clause():
    class RagService:
        def semantic_search(self, *_args, **_kwargs):
            raise AssertionError("Document metadata should not be sent to policy retrieval.")

    result = document_worker._retrieve_policies_operation({
        "structured_chunks": [{
            "header": "Document introduction",
            "text": (
                "MASTER TECHNOLOGY AND MANAGED SERVICES AGREEMENT. "
                "Between Tata Industries Limited and Apex Digital Infrastructure Services Pvt. Ltd. "
                "Effective Date: 1 April 2026. Agreement Term: Three years."
            ),
        }],
        "rag_service": RagService(),
    })

    assert result["enriched_candidates"] == []


def test_document_extraction_reads_every_pdf_page_and_docx_table(tmp_path):
    pdf_path = tmp_path / "multi-page.pdf"
    pdf = fitz.open()
    for page_text in ("First page confidentiality clause.", "Second page termination clause."):
        page = pdf.new_page()
        page.insert_text((72, 72), page_text)
    pdf.save(pdf_path)
    pdf.close()

    pdf_pages, _ = extract_text_and_confidence_all_pages(str(pdf_path), pdf_path.name)

    assert len(pdf_pages) == 2
    assert "confidentiality" in pdf_pages[0]["text"].lower()
    assert "termination" in pdf_pages[1]["text"].lower()

    docx_path = tmp_path / "terms.docx"
    document = docx.Document()
    document.add_paragraph("This agreement includes data protection terms.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Retention"
    table.cell(0, 1).text = "Delete after termination"
    document.save(docx_path)

    docx_pages, _ = extract_text_and_confidence_all_pages(str(docx_path), docx_path.name)

    assert len(docx_pages) == 1
    assert "Delete after termination" in docx_pages[0]["text"]


def test_upload_accepts_supported_document_and_rejects_unsupported_type(monkeypatch):
    class BackgroundTasks:
        def __init__(self):
            self.tasks = []

        def add_task(self, function, *args):
            self.tasks.append((function, args))

    class Database:
        def add(self, _document):
            pass

        def commit(self):
            pass

    user = SimpleNamespace(
        email="reviewer@example.com",
        role="Compliance Officer",
        business_unit="Legal",
    )
    monkeypatch.setattr(documents_api, "get_llm_config", lambda _unit: {
        "api_key": "test-key",
        "provider": "gemini",
        "llm_model": "gemini-test",
    })
    tasks = BackgroundTasks()
    result = asyncio.run(documents_api.upload_document(
        background_tasks=tasks,
        file=UploadFile(filename="agreement.txt", file=io.BytesIO(b"Complete agreement text")),
        business_unit="Legal",
        document_category="Vendor Agreement",
        confidentiality_level="Confidential",
        review_priority="High",
        current_user=user,
        db=Database(),
    ))

    assert result["job_id"]
    assert len(tasks.tasks) == 1

    with pytest.raises(HTTPException) as error:
        asyncio.run(documents_api.upload_document(
            background_tasks=BackgroundTasks(),
            file=UploadFile(filename="agreement.exe", file=io.BytesIO(b"not a document")),
            business_unit="Legal",
            document_category="Vendor Agreement",
            confidentiality_level="Confidential",
            review_priority="High",
            current_user=user,
            db=Database(),
        ))
    assert error.value.status_code == 415


def test_context_aware_chunking_preserves_sections_pages_and_long_text():
    pages = [
        {"page": 1, "text": "1. Confidentiality\n" + ("Protect all confidential information. " * 18)},
        {"page": 2, "text": "2. Termination\n" + ("Return data and provide transition support. " * 18)},
    ]

    chunks = segment_page_clauses_granular(pages, chunk_size=300, chunk_overlap=60)

    assert len(chunks) > 2
    assert any(chunk["header"] == "1. Confidentiality" for chunk in chunks)
    assert any(chunk["header"] == "2. Termination" for chunk in chunks)
    assert any(chunk["page"] == 2 for chunk in chunks)
    assert all(len(re.sub(r"\s+", "", chunk["text"])) > 20 for chunk in chunks)


def test_document_evaluation_retries_sections_individually_if_batch_is_incomplete():
    class ReasoningService:
        def __init__(self):
            self.batch_sizes = []

        def evaluate_risk_and_reasoning(self, clauses, **_kwargs):
            self.batch_sizes.append(len(clauses))
            if len(clauses) > 1:
                return [{"clause_type": "Confidentiality"}]
            return [{"clause_type": clauses[0]["clause_type"]}]

    reasoning = ReasoningService()
    result = document_worker._evaluate_clauses_operation({
        "enriched_candidates": [
            {"clause_type": "Confidentiality", "extracted_text": "Protect confidential information."},
            {"clause_type": "Termination", "extracted_text": "Provide transition support."},
        ],
        "normalization_service": document_worker.ClauseNormalizationService(),
        "reasoning_service": reasoning,
        "business_unit": "Legal",
        "user_role": "Compliance Officer",
    })

    assert len(result["final_clauses"]) == 2
    assert reasoning.batch_sizes == [2, 1, 1]


def test_langgraph_pipeline_contains_observed_processing_stages():
    stages = set(legal_pipeline_graph.get_graph().nodes)

    assert {
        "extract_text",
        "segment_clauses",
        "retrieve_policies",
        "evaluate_clauses",
        "persist_results",
    }.issubset(stages)


def test_langgraph_pipeline_preserves_database_and_job_context(monkeypatch):
    database = object()
    monkeypatch.setattr(document_worker, "publish_pipeline_event", lambda *args: None)

    def operation_result(expected_state, **updates):
        assert expected_state["db"] is database
        assert expected_state["job_id"] == "test-job"
        return updates

    monkeypatch.setattr(
        document_worker,
        "_extract_text_operation",
        lambda state: operation_result(
            state,
            pages_data=[{"page": 1, "text": "test clause"}],
            overall_confidence=99.0,
            pages_count=1,
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "_segment_clauses_operation",
        lambda state: operation_result(state, structured_chunks=[{"text": "test clause"}]),
    )
    monkeypatch.setattr(
        document_worker,
        "_retrieve_policies_operation",
        lambda state: operation_result(state, enriched_candidates=[]),
    )
    monkeypatch.setattr(
        document_worker,
        "_evaluate_clauses_operation",
        lambda state: operation_result(state, final_clauses=[]),
    )
    monkeypatch.setattr(
        document_worker,
        "_persist_results_operation",
        lambda state: operation_result(state, persisted_clause_count=0),
    )

    result = legal_pipeline_graph.invoke({
        "job_id": "test-job",
        "filename": "test.pdf",
        "file_path": "/tmp/test.pdf",
        "user_email": "reviewer@example.com",
        "user_role": "Compliance Officer",
        "business_unit": "Enterprise Legal",
        "db": database,
        "rag_service": object(),
        "normalization_service": object(),
        "reasoning_service": object(),
    })

    assert result["db"] is database
    assert result["persisted_clause_count"] == 0


def test_observed_node_events_exclude_document_content(monkeypatch):
    events = []
    monkeypatch.setattr(
        document_worker,
        "publish_pipeline_event",
        lambda db, *args: events.append(args[-1]),
    )

    result = document_worker._run_observed_node(
        {"db": object(), "job_id": "test-job"},
        "extract_text",
        1,
        "OCR_SCANNING",
        20,
        "Extracting text.",
        lambda state: {"pages_data": [{"text": "private document text"}]},
    )

    assert len(result["pages_data"]) == 1
    assert [event["status"] for event in events] == ["running", "completed"]
    assert events[1]["duration_ms"] >= 0
    assert "private document text" not in json.dumps(events)


def test_failed_node_event_records_type_without_exception_content(monkeypatch):
    events = []
    monkeypatch.setattr(
        document_worker,
        "publish_pipeline_event",
        lambda db, *args: events.append(args[-1]),
    )

    with pytest.raises(ValueError, match="private document text"):
        document_worker._run_observed_node(
            {"db": object(), "job_id": "test-job"},
            "extract_text",
            1,
            "OCR_SCANNING",
            20,
            "Extracting text.",
            lambda state: (_ for _ in ()).throw(ValueError("private document text")),
        )

    assert events[1]["error_type"] == "ValueError"
    assert "private document text" not in json.dumps(events)


def test_pipeline_telemetry_aggregates_node_runs_and_failures():
    class FakeQuery:
        def join(self, *args):
            return self

        def filter(self, *args):
            return self

        def order_by(self, *args):
            return self

        def limit(self, count):
            return self

        def all(self):
            return [
                SimpleNamespace(payload=json.dumps({
                    "langgraph_node": "extract_text",
                    "status": "completed",
                    "duration_ms": 24,
                })),
                SimpleNamespace(payload=json.dumps({
                    "langgraph_node": "extract_text",
                    "status": "failed",
                })),
                SimpleNamespace(payload=json.dumps({
                    "langgraph_node": "extract_text",
                    "status": "running",
                })),
            ]

    metrics = get_pipeline_observability(
        SimpleNamespace(query=lambda model: FakeQuery())
    )

    assert metrics["node_executions"] == 2
    assert metrics["nodes"] == [{
        "name": "extract_text",
        "runs": 1,
        "failures": 1,
        "average_duration_ms": 24,
    }]



def test_clause_reasoning_uses_smaller_batches_to_bound_provider_latency():
    class Normalizer:
        def normalize_clauses(self, clauses):
            return clauses

    class Reasoner:
        def __init__(self):
            self.batch_sizes = []

        def evaluate_risk_and_reasoning(self, clauses, **_kwargs):
            self.batch_sizes.append(len(clauses))
            return clauses

    reasoner = Reasoner()
    clauses = [
        {"clause_type": f"Clause {index}", "extracted_text": f"Text {index}"}
        for index in range(4)
    ]
    result = document_worker._evaluate_clauses_operation({
        "enriched_candidates": clauses,
        "normalization_service": Normalizer(),
        "reasoning_service": reasoner,
        "business_unit": "Enterprise Legal",
        "user_role": "Admin",
    })

    assert len(result["final_clauses"]) == 4
    assert reasoner.batch_sizes == [4]



def test_clause_json_failures_keep_typed_error_instead_of_runtime_error():
    class Normalizer:
        def normalize_clauses(self, clauses):
            return clauses

    class Reasoner:
        def evaluate_risk_and_reasoning(self, _clauses, **_kwargs):
            raise LLMStructuredOutputError("NVIDIA response did not include valid clause JSON.")

    with pytest.raises(LLMStructuredOutputError, match="valid clause JSON"):
        document_worker._evaluate_clauses_operation({
            "enriched_candidates": [{
                "clause_type": "Liability",
                "extracted_text": "Unlimited liability.",
            }],
            "normalization_service": Normalizer(),
            "reasoning_service": Reasoner(),
            "business_unit": "Procurement",
            "user_role": "Procurement Specialist",
        })


def test_pipeline_diagnostics_redact_nvidia_provider_tokens():
    token = "nvapi-abcdefghijklmnopqrstuvwxyz012345"
    safe = sanitize_provider_error(
        RuntimeError(f"provider rejected API key: {token}; HTTP 401 unauthorized"),
    )
    assert token not in safe
    assert "[REDACTED]" in safe
    assert "401" in safe


def test_minilm_collection_default_is_a_new_384_dimension_version():
    assert DEFAULT_QDRANT_COLLECTION == "tata_legal_knowledge_v5_minilm_l6_v2"
    assert RAGKnowledgeService.__init__.__code__ is not None



def test_unconfigured_new_business_unit_upload_is_blocked_with_admin_guidance(monkeypatch):
    monkeypatch.setattr(documents_api, "get_llm_config", lambda _business_unit: {
        "provider": "",
        "llm_model": "",
        "api_key": "",
        "is_configured": False,
        "config_source": "unconfigured",
    })

    class BackgroundTasks:
        def add_task(self, *_args, **_kwargs):
            raise AssertionError("A document must not be queued without an active provider.")

    user = SimpleNamespace(
        email="new.procurement@example.com",
        role="Procurement Specialist",
        business_unit="Procurement",
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(documents_api.upload_document(
            background_tasks=BackgroundTasks(),
            file=UploadFile(filename="new-vendor-agreement.txt", file=io.BytesIO(b"Vendor terms")),
            business_unit="Procurement",
            document_category="Vendor Agreement",
            confidentiality_level="Confidential",
            review_priority="High",
            current_user=user,
            db=object(),
        ))

    assert error.value.status_code == 503
    assert "All Business Units (default)" in error.value.detail



def test_policy_reindex_chunks_long_rules_with_reference_and_section_context():
    service = object.__new__(RAGKnowledgeService)
    policy = {
        "id": "policy-001",
        "reference_id": "POLICY-001",
        "title": "Supplier Liability",
        "category": "Liability",
        "jurisdiction": "India",
        "risk_level": "HIGH",
        "guidance": "The supplier liability must be capped.",
        "source_file": "liability.txt",
        "search_text": "1. Liability. " + ("The supplier liability must be capped and approved by Legal. " * 100),
        "guidelines": "Escalate uncapped liabilities.",
    }

    chunks = service._build_policy_embedding_chunks([policy])

    assert len(chunks) > 1
    assert all("Policy title: Supplier Liability" in chunk["embedding_text"] for chunk in chunks)
    assert all("Reference ID: POLICY-001" in chunk["embedding_text"] for chunk in chunks)
    assert all(chunk["chunk_count"] == len(chunks) for chunk in chunks)
    assert [chunk["chunk_index"] for chunk in chunks] == list(range(len(chunks)))
    assert len({chunk["point_id"] for chunk in chunks}) == len(chunks)


def test_uploaded_document_chunk_defaults_fit_local_minilm_context_and_keep_page_context():
    pages = [{
        "page": 1,
        "text": "1. LIABILITY AND INDEMNITY\n" + (
            "The supplier shall maintain a reasonable liability cap and indemnify the customer. "
            * 80
        ),
    }, {
        "page": 2,
        "text": "2. DATA RETENTION\n" + (
            "The supplier shall delete confidential information after expiry. "
            * 60
        ),
    }]

    chunks = segment_page_clauses_granular(pages)

    assert len(chunks) > 2
    assert all(len(chunk["text"]) <= 1020 for chunk in chunks)
    assert any("LIABILITY AND INDEMNITY" in chunk["text"] for chunk in chunks)
    assert any(chunk["page"] == 1 for chunk in chunks)
    assert any(chunk["page"] == 2 for chunk in chunks)



def test_robust_json_harvester_handles_nvidia_structured_envelopes_and_text_blocks():
    clause = {
        "clause_type": "Liability",
        "extracted_text": "The supplier accepts unlimited liability.",
    }
    assert robust_json_harvester({"analyses": [clause]}) == [clause]
    assert robust_json_harvester([
        {"type": "thinking", "thinking": "I should analyze the policy."},
        {"type": "text", "text": json.dumps({"analyses": [clause]})},
    ]) == [clause]


def test_nvidia_clause_reasoning_uses_plain_chat_json_and_output_token_budget(monkeypatch):
    captured = {}

    class FakeNvidiaModel:
        def invoke(self, prompt):
            captured["prompt"] = prompt
            return SimpleNamespace(content=json.dumps({"analyses": [{
                "clause_type": "Liability",
                "extracted_text": "The supplier accepts unlimited liability.",
                "confidence_score": 0.91,
                "risk_level": "HIGH",
                "risk_rationale": "Unlimited liability exceeds the approved cap in POLICY-LIAB-001.",
                "involved_party": "Supplier",
                "rag_reference_used": "POLICY-LIAB-001",
                "page_reference": "4",
                "obligation_owner": "Procurement",
                "recommended_action": "Escalate to Legal and negotiate a cap.",
                "proposed_redline": "The Supplier's aggregate liability shall be capped at 100% of annual fees.",
            }]}))

    def fake_invoke_nvidia(model, api_key, prompt, *, max_tokens, timeout_seconds):
        captured.update({
            "provider": "nvidia",
            "model": model,
            "api_key": api_key,
            "prompt": prompt,
            "max_tokens": max_tokens,
            "timeout_seconds": timeout_seconds,
        })
        return json.dumps({"analyses": [{
            "clause_type": "Liability",
            "extracted_text": "The supplier accepts unlimited liability.",
            "confidence_score": 0.91,
            "risk_level": "HIGH",
            "risk_rationale": "Unlimited liability exceeds the approved cap in POLICY-LIAB-001.",
            "involved_party": "Supplier",
            "rag_reference_used": "POLICY-LIAB-001",
            "page_reference": "4",
            "obligation_owner": "Procurement",
            "recommended_action": "Escalate to Legal and negotiate a cap.",
            "proposed_redline": "The Supplier's aggregate liability shall be capped at 100% of annual fees.",
        }]})

    monkeypatch.setattr(reasoning_service_module, "get_llm_config", lambda _unit: {
        "provider": "nvidia",
        "llm_model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "api_key": "test-nvidia-key",
        "is_configured": True,
        "config_source": "global_default",
    })
    monkeypatch.setattr(reasoning_service_module, "invoke_nvidia_chat_completion", fake_invoke_nvidia)

    source_clause = {
        "clause_type": "Liability",
        "extracted_text": "The supplier accepts unlimited liability.",
        "confidence_score": 0.91,
        "rag_reference_used": "POLICY-LIAB-001",
        "matched_policy_text": "Supplier liability shall be capped at 100% of annual fees.",
        "taxonomy_risk": "HIGH",
        "page_reference": "4",
    }
    result = LegalReasoningService().evaluate_risk_and_reasoning(
        [source_clause],
        business_unit="Procurement",
        user_role="Procurement Specialist",
    )

    assert len(result) == 1
    assert result[0]["risk_level"] == "HIGH"
    assert result[0]["rag_reference_used"] == "POLICY-LIAB-001"
    assert captured["provider"] == "nvidia"
    assert captured["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert captured["max_tokens"] == 2048
    assert captured["timeout_seconds"] == 30
    assert "Return exactly one JSON object" in captured["prompt"]
    assert "with_structured_output" not in captured["prompt"]


def test_nvidia_admin_connection_test_uses_plain_chat_completion(monkeypatch):
    from backend.api.v1 import admin_routes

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


def test_clause_reasoning_falls_back_to_single_clauses_after_empty_batch():
    class Normalizer:
        def normalize_clauses(self, clauses):
            return clauses

    class Reasoner:
        def __init__(self):
            self.calls = []

        def evaluate_risk_and_reasoning(self, clauses, **_kwargs):
            self.calls.append(len(clauses))
            if len(clauses) > 1:
                raise LLMStructuredOutputError("NVIDIA returned an empty final answer.")
            return [{**clauses[0], "risk_level": "HIGH"}]

    reasoner = Reasoner()
    clauses = [
        {"clause_type": f"Clause {index}", "extracted_text": f"Text {index}"}
        for index in range(4)
    ]
    result = document_worker._evaluate_clauses_operation({
        "enriched_candidates": clauses,
        "normalization_service": Normalizer(),
        "reasoning_service": reasoner,
        "business_unit": "Enterprise Legal",
        "user_role": "Admin",
    })

    assert len(result["final_clauses"]) == 4
    assert reasoner.calls == [4, 1, 1, 1, 1]


def test_empty_nvidia_final_answer_is_structured_output_error(monkeypatch):
    monkeypatch.setattr(reasoning_service_module, "get_llm_config", lambda _unit: {
        "provider": "nvidia",
        "llm_model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "api_key": "test-nvidia-key",
        "is_configured": True,
    })
    captured = {}
    def empty_answer(_model, _api_key, _prompt, *, max_tokens, timeout_seconds):
        captured.update({"max_tokens": max_tokens, "timeout_seconds": timeout_seconds})
        return ""
    monkeypatch.setattr(reasoning_service_module, "invoke_nvidia_chat_completion", empty_answer)

    with pytest.raises(LLMStructuredOutputError, match="0 valid clause analyses"):
        LegalReasoningService().evaluate_risk_and_reasoning(
            [{
                "clause_type": "Liability",
                "extracted_text": "Supplier accepts unlimited liability.",
                "rag_reference_used": "MISSING-POLICY",
            }],
            business_unit="Enterprise Legal",
        )

    assert captured == {"max_tokens": 2048, "timeout_seconds": 30}


def test_reasoning_node_completion_preserves_latest_clause_progress(monkeypatch):
    progress_event = SimpleNamespace(
        step="REASONING_EVALUATION",
        progress=94,
        message="Evaluated 8 of 8 clause sections.",
        payload=json.dumps({
            "langgraph_node": "evaluate_clauses",
            "status": "running",
            "completed_clauses": 8,
            "total_clauses": 8,
        }),
    )

    class Query:
        def filter(self, *_args):
            return self

        def order_by(self, *_args):
            return self

        def first(self):
            return progress_event

    db = SimpleNamespace(query=lambda *_args: Query())
    published = []
    monkeypatch.setattr(
        document_worker,
        "publish_pipeline_event",
        lambda _db, *args: published.append(args),
    )

    result = document_worker._run_observed_node(
        {"db": db, "job_id": "progress-job"},
        "evaluate_clauses",
        4,
        "REASONING_EVALUATION",
        80,
        "Running legal reasoning and risk classification.",
        lambda _state: {"final_clauses": [{"clause_type": "Liability"}]},
    )

    assert result["final_clauses"]
    # Completion event must not reset the final clause progress to 80%.
    assert published[-1][3] == 94
    assert published[-1][4] == "Evaluated 8 of 8 clause sections."


def test_document_vector_cleanup_is_scoped_to_job_id():
    service = object.__new__(RAGKnowledgeService)
    service.collection_name = "test-legal-policies"
    service.qdrant = FakeQdrant()
    service.qdrant.collection_names.add(service.collection_name)

    operation_id = service.delete_document_knowledge("job-123")

    assert operation_id == 1
    condition = service.qdrant.last_delete_filter.must[0]
    assert condition.key == "job_id"
    assert condition.match.value == "job-123"


def test_document_vector_cleanup_is_safe_when_qdrant_is_not_configured():
    service = object.__new__(RAGKnowledgeService)
    service.qdrant = None

    assert service.delete_document_knowledge("job-123") == 0
