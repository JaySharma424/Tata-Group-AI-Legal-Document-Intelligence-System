import logging
import math
import os
import re
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from qdrant_client import QdrantClient
from langchain_text_splitters import RecursiveCharacterTextSplitter
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)
from sqlalchemy import text

from backend.database import Base, SessionLocal, engine
from backend.models import KnowledgeBaseModel

logger = logging.getLogger(__name__)


EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_VECTOR_DIMENSION = 384
DEFAULT_QDRANT_COLLECTION = "tata_legal_knowledge_v5_minilm_l6_v2"
MIN_POLICY_RELEVANCE_SCORE = 0.48


@lru_cache(maxsize=2)
def _load_local_embedding_model(model_name: str, device: str):
    """Load one reusable local sentence-transformers model per process."""
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(model_name, device=device)
    model.max_seq_length = min(int(getattr(model, "max_seq_length", 256)), 256)
    return model


class RAGKnowledgeService:
    def __init__(self, storage_path: str = "./backend/storage/qdrant_db"):
        self.collection_name = os.getenv("QDRANT_COLLECTION", DEFAULT_QDRANT_COLLECTION).strip()
        self.vector_dim = EMBEDDING_VECTOR_DIMENSION
        self.embedding_model_name = (
            os.getenv("EMBEDDING_MODEL_NAME") or EMBEDDING_MODEL_NAME
        ).strip()
        self.embedding_device = (os.getenv("EMBEDDING_DEVICE") or "cpu").strip()
        self.embedding_provider = "sentence-transformers"
        self.embedding_configured = True

        try:
            Base.metadata.create_all(bind=engine)
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE knowledge_base ADD COLUMN IF NOT EXISTS risk_level VARCHAR DEFAULT 'MEDIUM';"
                ))
        except Exception as exc:
            logger.warning("Knowledge base schema check failed (%s)", type(exc).__name__)

        qdrant_url = (os.getenv("QDRANT_URL") or "").strip()
        qdrant_api_key = (os.getenv("QDRANT_API_KEY") or "").strip()
        self.qdrant_configured = bool(qdrant_url and qdrant_api_key)
        self.qdrant_configuration_incomplete = bool(qdrant_url) != bool(qdrant_api_key)
        self.qdrant: Optional[QdrantClient] = None
        self.qdrant_initialization_error: Optional[str] = None

        if self.qdrant_configured:
            if not qdrant_url.startswith(("http://", "https://")):
                qdrant_url = f"https://{qdrant_url}"
            try:
                self.qdrant = QdrantClient(url=qdrant_url, api_key=qdrant_api_key, timeout=25)
            except Exception as exc:
                self.qdrant_initialization_error = type(exc).__name__
                logger.error("Qdrant client initialization failed (%s)", self.qdrant_initialization_error)

    def _fit_vector(self, values: List[float]) -> List[float]:
        vector = np.asarray(values, dtype=np.float32).reshape(-1)
        if vector.size != self.vector_dim:
            raise ValueError(
                f"Local embedding model returned {vector.size} dimensions; "
                f"expected {self.vector_dim}."
            )
        if not np.isfinite(vector).all():
            raise ValueError("Local embedding model returned non-finite values.")
        return vector.tolist()

    def _get_embeddings(self, texts: List[str]) -> List[List[float]]:
        if not texts or any(not isinstance(item, str) or not item.strip() for item in texts):
            raise ValueError("Embedding inputs must be non-empty strings.")

        try:
            model_name = getattr(self, "embedding_model_name", EMBEDDING_MODEL_NAME)
            device = getattr(self, "embedding_device", "cpu")
            vector_dim = getattr(self, "vector_dim", EMBEDDING_VECTOR_DIMENSION)
            model = _load_local_embedding_model(model_name, device)
            encoded = model.encode(
                [item[:8000] for item in texts],
                batch_size=max(1, int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))),
                show_progress_bar=False,
                convert_to_numpy=True,
                normalize_embeddings=True,
            )
            vectors = np.asarray(encoded, dtype=np.float32)
            if vectors.ndim != 2 or vectors.shape != (len(texts), vector_dim):
                raise ValueError(
                    f"Embedding batch has shape {vectors.shape}; expected "
                    f"({len(texts)}, {vector_dim})."
                )
            if not np.isfinite(vectors).all():
                raise ValueError("Embedding model returned non-finite values.")
            return [self._fit_vector(vector) for vector in vectors]
        except Exception:
            logger.exception(
                "Local embedding generation failed (model=%s, device=%s).",
                getattr(self, "embedding_model_name", EMBEDDING_MODEL_NAME),
                getattr(self, "embedding_device", "cpu"),
            )
            raise

    def _get_embedding(self, text_input: str) -> List[float]:
        vector_dim = getattr(self, "vector_dim", EMBEDDING_VECTOR_DIMENSION)
        if not text_input.strip():
            return [0.0] * vector_dim
        try:
            return self._get_embeddings([text_input])[0]
        except Exception as exc:
            logger.warning("Local query embedding unavailable (%s). Using BM25 fallback.", type(exc).__name__)
            return [0.0] * vector_dim

    def health_status(self) -> Dict[str, Any]:
        base = {
            "collection": self.collection_name,
            "points_count": None,
            "vectors_count": None,
            "embedding_provider": getattr(self, "embedding_provider", "sentence-transformers"),
            "embedding_model": getattr(self, "embedding_model_name", EMBEDDING_MODEL_NAME),
            "embedding_dimension": getattr(self, "vector_dim", EMBEDDING_VECTOR_DIMENSION),
            "embedding_configured": bool(getattr(self, "embedding_configured", True)),
        }
        if self.qdrant_configuration_incomplete:
            return {**base, "status": "misconfigured"}
        if not self.qdrant_configured:
            return {**base, "status": "not_configured"}
        if self.qdrant is None:
            return {
                **base,
                "status": "unavailable",
                "error_type": self.qdrant_initialization_error or "ClientInitializationError",
            }

        try:
            collection = self.qdrant.get_collection(collection_name=self.collection_name)
            return {
                **base,
                "status": "connected",
                "points_count": collection.points_count,
                "vectors_count": collection.vectors_count,
            }
        except Exception as exc:
            logger.warning("Qdrant health check failed (%s)", type(exc).__name__)
            return {**base, "status": "unavailable", "error_type": type(exc).__name__}

    @staticmethod
    def _record_to_candidate(policy: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "uuid": str(policy["id"]),
            "ref": policy["reference_id"],
            "title": policy["title"],
            "clause_type": policy["category"],
            "policy_text": policy["guidance"],
            "guidelines": policy.get("guidelines", policy["guidance"]),
            "source": policy["source_file"],
            "text": policy["search_text"],
            "risk_level": policy["risk_level"],
        }

    def hybrid_search(
        self,
        query: str,
        top_k: int = 3,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieve policy *chunks* with BM25 + dense search, then deduplicate by citation."""
        if not query.strip() or top_k < 1:
            return []

        category_filter = (filters or {}).get("category")
        policies = getattr(self, "_knowledge_records_cache", None)
        if policies is None:
            policies = self._load_knowledge_records()
            self._knowledge_records_cache = policies
        if category_filter:
            policies = [
                policy for policy in policies
                if str(policy.get("category", "")).casefold() == str(category_filter).casefold()
            ]
        if not policies:
            return []

        # Use the exact same context-aware chunks that are embedded into Qdrant.
        # This keeps lexical and vector retrieval at the same granularity.
        chunks = self._build_policy_embedding_chunks(policies)
        if not chunks:
            return []
        chunk_by_key = {
            f"{chunk['reference_id']}::{chunk['chunk_index']}": chunk
            for chunk in chunks
        }

        stop_words = {
            "a", "an", "and", "are", "as", "at", "be", "been", "being", "by",
            "for", "from", "in", "into", "is", "it", "of", "on", "or", "that",
            "the", "their", "this", "to", "under", "with", "within", "will",
            "shall", "must", "may", "any", "all", "such", "not", "no", "where",
            "which", "including", "including", "each", "other", "than", "after",
            "before", "upon", "between", "through", "during", "unless",
        }
        tokenize = lambda value: [
            token for token in re.findall(r"[a-z0-9][a-z0-9.-]+", str(value).lower())
            if len(token) > 2 and token not in stop_words
        ]
        query_tokens = tokenize(query)
        if not query_tokens:
            query_tokens = re.findall(r"[a-z0-9][a-z0-9.-]+", query.lower())
        if not query_tokens:
            return []
        query_token_set = set(query_tokens)

        chunk_tokens = {
            key: tokenize(chunk.get("embedding_text", ""))
            for key, chunk in chunk_by_key.items()
        }
        document_frequency: Dict[str, int] = {}
        for tokens in chunk_tokens.values():
            for token in set(tokens):
                document_frequency[token] = document_frequency.get(token, 0) + 1

        document_count = len(chunk_tokens)
        average_length = (
            sum(len(tokens) for tokens in chunk_tokens.values()) / document_count
            if document_count else 1.0
        )
        bm25_k1, bm25_b = 1.5, 0.75
        lexical_scores: Dict[str, float] = {}
        for key, tokens in chunk_tokens.items():
            frequencies: Dict[str, int] = {}
            for token in tokens:
                frequencies[token] = frequencies.get(token, 0) + 1
            score = 0.0
            for token in query_token_set:
                term_frequency = frequencies.get(token, 0)
                if not term_frequency:
                    continue
                inverse_frequency = math.log(
                    1 + (document_count - document_frequency[token] + 0.5)
                    / (document_frequency[token] + 0.5)
                )
                length_normalization = term_frequency + bm25_k1 * (
                    1 - bm25_b + bm25_b * len(tokens) / max(average_length, 1.0)
                )
                score += inverse_frequency * (
                    term_frequency * (bm25_k1 + 1) / length_normalization
                )
            if score > 0:
                lexical_scores[key] = score

        lexical_order = sorted(lexical_scores, key=lexical_scores.get, reverse=True)
        lexical_ranks = {key: rank for rank, key in enumerate(lexical_order, start=1)}
        semantic_items: Dict[str, Dict[str, Any]] = {}
        query_vector = self._get_embedding(query[:1500])
        has_vector = bool(query_vector) and any(value != 0.0 for value in query_vector)

        if has_vector and getattr(self, "qdrant_configured", False) and getattr(self, "qdrant", None):
            try:
                query_filter = None
                if category_filter:
                    query_filter = Filter(
                        should=[
                            FieldCondition(key="clause_type", match=MatchValue(value=category_filter)),
                            FieldCondition(key="category", match=MatchValue(value=category_filter)),
                        ]
                    )
                results = self.qdrant.search(
                    collection_name=self.collection_name,
                    query_vector=query_vector,
                    query_filter=query_filter,
                    limit=max(top_k * 12, 48),
                )
                for result in results or []:
                    payload = result.payload or {}
                    reference_id = str(payload.get("ref", ""))
                    chunk_index = int(payload.get("chunk_index", 0) or 0)
                    key = f"{reference_id}::{chunk_index}"
                    chunk = chunk_by_key.get(key)
                    if not chunk:
                        continue
                    semantic_score = max(0.0, min(1.0, float(result.score)))
                    existing = semantic_items.get(key)
                    if existing is None or semantic_score > existing["semantic_score"]:
                        semantic_items[key] = {
                            "chunk": chunk,
                            "semantic_score": semantic_score,
                        }
            except Exception as exc:
                logger.warning("Qdrant semantic search failed (%s); retaining BM25 candidates.", type(exc).__name__)

        semantic_order = sorted(
            semantic_items,
            key=lambda key: semantic_items[key]["semantic_score"],
            reverse=True,
        )
        semantic_ranks = {key: rank for rank, key in enumerate(semantic_order, start=1)}
        candidate_keys = set(semantic_ranks) | set(lexical_ranks)
        if not candidate_keys:
            return []

        max_bm25 = max(lexical_scores.values(), default=0.0)
        scored_by_reference: Dict[str, Dict[str, Any]] = {}
        for key in candidate_keys:
            chunk = chunk_by_key.get(key)
            if not chunk:
                continue
            semantic_score = (
                semantic_items[key]["semantic_score"] if key in semantic_items else 0.0
            )
            bm25_score = lexical_scores.get(key, 0.0)
            bm25_normalized = bm25_score / max_bm25 if max_bm25 else 0.0
            tokens = set(chunk_tokens.get(key, []))
            keyword_score = (
                len(query_token_set.intersection(tokens)) / len(query_token_set)
                if query_token_set else 0.0
            )
            has_semantic = key in semantic_ranks
            # Relative BM25 strength is combined with actual query-term coverage;
            # RRF is retained as a tie-breaker, never used as relevance itself.
            relevance_score = (
                0.50 * semantic_score + 0.30 * bm25_normalized + 0.20 * keyword_score
                if has_semantic
                else 0.65 * bm25_normalized + 0.35 * keyword_score
            )
            rrf = sum(
                1.0 / (60 + rank)
                for rank in (semantic_ranks.get(key), lexical_ranks.get(key))
                if rank is not None
            )
            candidate = self._record_to_candidate(chunk)
            candidate.update({
                "policy_text": chunk.get("embedding_text") or candidate["policy_text"],
                "text": chunk.get("embedding_text") or candidate["text"],
                "matched_chunk_text": chunk.get("embedding_text", ""),
                "chunk_index": chunk.get("chunk_index", 0),
                "chunk_count": chunk.get("chunk_count", 1),
                "score": round(relevance_score, 4),
                "relevance_score": round(relevance_score, 4),
                "semantic_score": round(semantic_score, 4) if has_semantic else None,
                "bm25_score": round(bm25_score, 4),
                "bm25_normalized": round(bm25_normalized, 4),
                "keyword_score": round(keyword_score, 4),
                "rerank_score": round(rrf, 6),
                "search_method": (
                    "hybrid" if has_semantic and key in lexical_ranks
                    else "semantic" if has_semantic else "bm25"
                ),
            })
            reference_id = chunk["reference_id"]
            previous = scored_by_reference.get(reference_id)
            if previous is None or (
                candidate["score"], candidate["rerank_score"]
            ) > (previous["score"], previous["rerank_score"]):
                scored_by_reference[reference_id] = candidate

        ranked = sorted(
            scored_by_reference.values(),
            key=lambda item: (item["score"], item["rerank_score"]),
            reverse=True,
        )
        return ranked[:top_k]

    def semantic_search(
        self,
        query: str,
        top_k: int = 3,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        return self.hybrid_search(query, top_k=top_k, filters=filters)

    def retrieve_context(
        self,
        query_text: str = "",
        category_filter: Optional[str] = None,
        top_k: int = 3,
        **kwargs: Any,
    ) -> List[Dict[str, Any]]:
        query = kwargs.get("query", query_text)
        filters = {"category": category_filter} if category_filter else None
        return self.semantic_search(query, top_k=top_k, filters=filters)

    def _load_static_policy_records(self) -> List[Dict[str, str]]:
        policy_directory = Path(__file__).resolve().parents[1] / "data" / "knowledge_base"
        records: Dict[str, Dict[str, str]] = {}
        for path in sorted(policy_directory.glob("*.txt")):
            content = path.read_text(encoding="utf-8")
            for block in re.split(r"\n\s*\n", content.strip()):
                fields: Dict[str, str] = {}
                for line in block.splitlines():
                    if ":" in line:
                        key, value = line.split(":", 1)
                        fields[key.strip().upper()] = value.strip()
                reference_id = fields.get("REFERENCE_ID")
                if not reference_id:
                    continue
                title = fields.get("TITLE", reference_id)
                category = fields.get("CATEGORY", "General Provision")
                guidance = fields.get("GUIDANCE", "")
                records[reference_id] = {
                    "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"tata-legal:{reference_id}")),
                    "reference_id": reference_id,
                    "title": title,
                    "category": category,
                    "jurisdiction": fields.get("JURISDICTION", "Global"),
                    "risk_level": fields.get("RISK_LEVEL", "MEDIUM"),
                    "guidance": guidance,
                    "source_file": path.name,
                    "search_text": " ".join((title, category, guidance)).strip(),
                    "guidelines": fields.get("HANDLING_GUIDELINES", ""),
                }
        return list(records.values())

    def _load_knowledge_records(self) -> List[Dict[str, str]]:
        records: Dict[str, Dict[str, str]] = {}
        db = SessionLocal()
        try:
            for policy in db.query(KnowledgeBaseModel).all():
                records[policy.reference_id] = {
                    "id": str(policy.id),
                    "reference_id": policy.reference_id,
                    "title": policy.title,
                    "category": policy.category,
                    "jurisdiction": policy.jurisdiction or "Global",
                    "risk_level": policy.risk_level or "MEDIUM",
                    "guidance": policy.guidance,
                    "source_file": policy.source_file,
                    "search_text": policy.search_text or " ".join(
                        (policy.title, policy.category, policy.guidance)
                    ),
                    "guidelines": policy.guidance,
                }
        finally:
            db.close()

        for policy in self._load_static_policy_records():
            records.setdefault(policy["reference_id"], policy)
        return list(records.values())

    def _build_policy_embedding_chunks(
        self,
        records: List[Dict[str, Any]],
        chunk_size: int = 900,
        chunk_overlap: int = 120,
    ) -> List[Dict[str, Any]]:
        """Split long policy records on paragraph/sentence boundaries with citation context."""
        chunks: List[Dict[str, Any]] = []
        for record in records:
            reference_id = str(record.get("reference_id") or record.get("id") or "POLICY")
            context_header = "\n".join([
                f"Policy title: {record.get('title', '')}",
                f"Category: {record.get('category', '')}",
                f"Reference ID: {reference_id}",
                f"Jurisdiction: {record.get('jurisdiction', 'Global')}",
            ]).strip()
            # Index the actual policy guidance as well as its curated search
            # summary. Older rows may have a short search_text that otherwise
            # hides the operative rule from both BM25 and vector retrieval.
            source_parts = []
            for value in (
                record.get("search_text", ""),
                record.get("guidance", ""),
                record.get("guidelines", ""),
            ):
                value = str(value or "").strip()
                if value and value not in source_parts:
                    source_parts.append(value)
            source_text = "\n\n".join(source_parts)
            if not source_text:
                continue

            content_limit = max(200, chunk_size - len(context_header) - 32)
            splitter = RecursiveCharacterTextSplitter(
                chunk_size=content_limit,
                chunk_overlap=min(chunk_overlap, content_limit - 1),
                separators=["\n\n", "\n", ". ", "; ", ", ", " ", ""],
                length_function=len,
                is_separator_regex=False,
            )
            sections = splitter.split_text(source_text) or [source_text]
            for chunk_index, section in enumerate(sections):
                embedding_text = (
                    f"{context_header}\nPolicy section {chunk_index + 1}/{len(sections)}:\n"
                    f"{section.strip()}"
                )
                chunk_record = dict(record)
                source_id = str(record.get("id") or reference_id)
                chunk_record.update({
                    "point_id": str(uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"tata-legal-policy:{source_id}:chunk:{chunk_index}",
                    )),
                    "embedding_text": embedding_text,
                    "chunk_context": context_header,
                    "chunk_index": chunk_index,
                    "chunk_count": len(sections),
                })
                chunks.append(chunk_record)
        return chunks

    def _ensure_collection(self) -> None:
        if not self.qdrant:
            raise RuntimeError("Qdrant is not configured.")

        collection_names = {
            collection.name for collection in self.qdrant.get_collections().collections
        }
        if self.collection_name not in collection_names:
            self.qdrant.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(size=self.vector_dim, distance=Distance.COSINE),
            )
            return

        info = self.qdrant.get_collection(collection_name=self.collection_name)
        vectors = info.config.params.vectors
        if isinstance(vectors, dict) or vectors.size != self.vector_dim:
            raise RuntimeError(
                f"Qdrant collection '{self.collection_name}' must use one unnamed "
                f"{self.vector_dim}-dimension vector."
            )

    def sync_knowledge_base_to_qdrant(self, batch_size: int = 20) -> Dict[str, Any]:
        if not self.qdrant_configured or not self.qdrant:
            raise RuntimeError("Both QDRANT_URL and QDRANT_API_KEY must be configured.")
        if batch_size < 1:
            raise ValueError("batch_size must be greater than zero.")

        records = self._load_knowledge_records()
        if not records:
            raise RuntimeError("No knowledge base policies were found to index.")
        chunks = self._build_policy_embedding_chunks(records)
        if not chunks:
            raise RuntimeError("No non-empty policy chunks were produced for embedding.")
        self._ensure_collection()

        upserted = 0
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start:start + batch_size]
            vectors = self._get_embeddings([record["embedding_text"] for record in batch])
            points = []
            for record, vector in zip(batch, vectors):
                payload = {
                    "knowledge_id": record["id"],
                    "ref": record["reference_id"],
                    "title": record["title"],
                    "category": record["category"],
                    "clause_type": record["category"],
                    "jurisdiction": record["jurisdiction"],
                    "risk_level": record["risk_level"],
                    "policy_text": record["guidance"],
                    "guidelines": record["guidelines"],
                    "source": record["source_file"],
                    "text": record["embedding_text"],
                    "chunk_context": record["chunk_context"],
                    "chunk_index": record["chunk_index"],
                    "chunk_count": record["chunk_count"],
                }
                points.append(PointStruct(id=record["point_id"], vector=vector, payload=payload))

            self.qdrant.upsert(
                collection_name=self.collection_name,
                points=points,
                wait=True,
            )
            upserted += len(points)

        return {
            "collection": self.collection_name,
            "embedding_provider": getattr(self, "embedding_provider", "sentence-transformers"),
            "embedding_model": getattr(self, "embedding_model_name", EMBEDDING_MODEL_NAME),
            "embedding_dimension": getattr(self, "vector_dim", EMBEDDING_VECTOR_DIMENSION),
            "source_records": len(records),
            "embedding_chunks": len(chunks),
            "upserted_points": upserted,
        }

    def delete_document_knowledge(self, doc_id: str) -> int:
        """Delete only document-scoped vectors tagged with this job_id.

        Policy knowledge points do not carry job_id and therefore cannot be
        selected by this filter. Current document upsert is intentionally a
        no-op, so this normally removes zero points.
        """
        if not doc_id or not self.qdrant:
            return 0
        result = self.qdrant.delete(
            collection_name=self.collection_name,
            points_selector=Filter(
                must=[FieldCondition(key="job_id", match=MatchValue(value=doc_id))]
            ),
            wait=True,
        )
        return int(getattr(result, "operation_id", 0) or 0)

    def upsert_document_knowledge(self, doc_id: str, clauses: List[Dict]):
        return None
