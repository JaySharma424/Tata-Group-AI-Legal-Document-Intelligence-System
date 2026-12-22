import json

from backend.services.rag_service import RAGKnowledgeService


def main() -> int:
    try:
        result = RAGKnowledgeService().sync_knowledge_base_to_qdrant()
    except Exception as exc:
        print(json.dumps({
            "status": "failed",
            "error_type": type(exc).__name__,
        }))
        return 1

    print(json.dumps({"status": "completed", **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
