"""Backward-compatible entry point for the canonical local MiniLM Qdrant sync."""

from backend.scripts.sync_qdrant import main


if __name__ == "__main__":
    raise SystemExit(main())
