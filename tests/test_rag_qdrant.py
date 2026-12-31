import asyncio
import io
import json
import re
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
from backend.services.rag_service import RAGKnowledgeService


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
        assert vectors_config.size == 768
        self.collection_names.add(collection_name)

    def get_collection(self, collection_name):
        assert collection_name in self.collection_names
        return SimpleNamespace(
            config=SimpleNamespace(
                params=SimpleNamespace(
                    vectors=VectorParams(size=768, distance=Distance.COSINE)
                )
            )
        )

    def upsert(self, collection_name, points, wait):
        assert collection_name in self.collection_names
        assert wait is True
        self.points.update({str(point.id): point for point in points})


def test_static_policy_files_load_structured_references():
    service = object.__new__(RAGKnowledgeService)

    policies = service._load_static_policy_records()

    assert policies
    assert all(policy["reference_id"] and policy["guidance"] for policy in policies)
    assert all(len(policy["id"]) == 36 for policy in policies)


def test_qdrant_sync_creates_collection_and_upserts_idempotently(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.collection_name = "test-legal-policies"
    service.vector_dim = 768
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
        lambda texts: [[0.1] * 768 for _ in texts],
    )

    first_sync = service.sync_knowledge_base_to_qdrant()
    first_ids = set(service.qdrant.points)
    second_sync = service.sync_knowledge_base_to_qdrant()

    assert first_sync["upserted_points"] == 1
    assert second_sync["upserted_points"] == 1
    assert first_ids == set(service.qdrant.points)
    assert service.qdrant.points[next(iter(first_ids))].payload["ref"] == "POLICY-001"


def test_vertex_embedding_client_uses_project_identity(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    expected_client = object()
    monkeypatch.setenv("GEMINI_EMBEDDING_PROVIDER", "vertexai")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "legal-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    monkeypatch.setattr(
        "backend.services.rag_service.genai.Client",
        lambda **kwargs: (kwargs, expected_client),
    )

    client_options, client = service._create_embedding_client("ignored-api-key")

    assert client is expected_client
    assert client_options["vertexai"] is True
    assert client_options["project"] == "legal-project"
    assert client_options["location"] == "us-central1"
    assert client_options["http_options"].timeout == 120_000
    assert client_options["http_options"].retry_options.attempts == 1


def test_lexical_fallback_retrieves_policy_without_qdrant(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.vector_dim = 768
    service.has_api_key = False
    service.client = None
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
    service.has_api_key = False
    service.client = None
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
    monkeypatch.setattr(service, "_get_embedding", lambda _query: [0.0] * 768)

    results = service.hybrid_search("data retention period and deletion", top_k=2)

    assert results[0]["ref"] == "POLICY-RETENTION"
    assert results[0]["search_method"] == "keyword"
    assert results[0]["keyword_score"] == 1.0
    assert results[0]["rerank_score"] == results[0]["score"]


def test_semantic_search_combines_keyword_and_vector_ranks(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    service.has_api_key = True
    service.client = object()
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
    monkeypatch.setattr(service, "_get_embedding", lambda _query: [0.1] * 768)

    results = service.semantic_search("data retention period and deletion", top_k=2)

    assert results[0]["ref"] == "POLICY-RETENTION"
    assert results[0]["search_method"] == "hybrid"
    assert results[0]["semantic_score"] == 0.7
    assert results[0]["keyword_score"] > 0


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



def test_gemini_embedding_client_uses_dedicated_gcp_key_with_bounded_retries(monkeypatch):
    service = object.__new__(RAGKnowledgeService)
    captured = {}
    expected_client = object()
    monkeypatch.setenv("GEMINI_EMBEDDING_PROVIDER", "api_key")
    monkeypatch.setenv("GEMINI_API_KEY", "gcp-gemini-secret")
    monkeypatch.setattr(
        "backend.services.rag_service.genai.Client",
        lambda **kwargs: captured.update(kwargs) or expected_client,
    )

    client = service._create_embedding_client("gcp-gemini-secret")

    assert client is expected_client
    assert captured["api_key"] == "gcp-gemini-secret"
    assert captured["http_options"].timeout == 120_000
    assert captured["http_options"].retry_options.attempts == 1


def test_embedding_requests_do_not_add_a_second_retry_layer_by_default():
    import inspect

    assert inspect.signature(RAGKnowledgeService._get_embeddings).parameters["retries"].default == 1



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
    assert reasoner.batch_sizes == [3, 1]
