import json
from types import SimpleNamespace

import pytest
from qdrant_client.models import Distance, VectorParams

from backend.api.v1.monitoring import get_pipeline_observability
from backend.document_pipeline.legal_graph import legal_pipeline_graph
from backend.document_pipeline.workers import document_worker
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
    assert client_options == {
        "vertexai": True,
        "project": "legal-project",
        "location": "us-central1",
    }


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
