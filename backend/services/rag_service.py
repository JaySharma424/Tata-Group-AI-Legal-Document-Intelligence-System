import logging
import math
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from google import genai
from google.genai import types
from qdrant_client import QdrantClient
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


class RAGKnowledgeService:
    def __init__(self, storage_path: str = "./backend/storage/qdrant_db"):
        self.collection_name = os.getenv("QDRANT_COLLECTION", "tata_legal_knowledge_v4").strip()
        self.vector_dim = 768

        try:
            Base.metadata.create_all(bind=engine)
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE knowledge_base ADD COLUMN IF NOT EXISTS risk_level VARCHAR DEFAULT 'MEDIUM';"
                ))
        except Exception as exc:
            logger.warning("Knowledge base schema check failed (%s)", type(exc).__name__)

        # Embeddings use the dedicated GCP Gemini secret, never the active
        # business-unit reasoning provider key (which may be an NVIDIA key).
        google_key = (
            os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
        ).strip()

        try:
            self.client = self._create_embedding_client(google_key)
            self.has_api_key = self.client is not None
        except Exception as exc:
            logger.warning("Gemini embedding client initialization failed (%s)", type(exc).__name__)
            self.client = None
            self.has_api_key = False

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

    def _create_embedding_client(self, google_key: Optional[str]):
        self.embedding_provider = os.getenv("GEMINI_EMBEDDING_PROVIDER", "api_key").strip().lower()
        if self.embedding_provider == "vertexai":
            project = os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCLOUD_PROJECT")
            location = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1").strip()
            if not project:
                raise ValueError("GOOGLE_CLOUD_PROJECT is required for Vertex AI embeddings.")
            return genai.Client(
                vertexai=True,
                project=project,
                location=location,
                http_options=types.HttpOptions(
                    timeout=120_000,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        if self.embedding_provider not in {"api_key", "google"}:
            raise ValueError("GEMINI_EMBEDDING_PROVIDER must be 'api_key' or 'vertexai'.")
        if not google_key:
            return None
        return genai.Client(
            api_key=google_key,
            http_options=types.HttpOptions(
                timeout=120_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def _fit_vector(self, values: List[float]) -> List[float]:
        vector = list(values[:self.vector_dim])
        if len(vector) < self.vector_dim:
            vector.extend([0.0] * (self.vector_dim - len(vector)))
        return vector

    def _get_embeddings(self, texts: List[str], retries: int = 1) -> List[List[float]]:
        if not self.has_api_key or not self.client:
            raise RuntimeError("Gemini embeddings are not configured.")
        if not texts or any(not item.strip() for item in texts):
            raise ValueError("Embedding inputs must not be empty.")

        for attempt in range(retries):
            try:
                response = self.client.models.embed_content(
                    model="gemini-embedding-001",
                    contents=[item[:2000] for item in texts],
                    config=types.EmbedContentConfig(output_dimensionality=self.vector_dim),
                )
                embeddings = response.embeddings if response else None
                if embeddings and len(embeddings) == len(texts):
                    vectors = [self._fit_vector(list(item.values)) for item in embeddings]
                    if all(any(value != 0.0 for value in vector) for vector in vectors):
                        return vectors
                raise RuntimeError("Embedding provider returned an incomplete or empty vector batch.")
            except Exception as exc:
                status_code = getattr(exc, "status_code", None)
                if status_code is None:
                    status_code = getattr(exc, "code", None)
                logger.warning(
                    "Gemini embedding request failed on attempt %s (%s, status=%s)",
                    attempt + 1,
                    type(exc).__name__,
                    status_code,
                )
                if attempt + 1 < retries:
                    time.sleep(0.2 * (attempt + 1))

        raise RuntimeError("Gemini embedding request failed after retries.")

    def _get_embedding(self, text_input: str) -> List[float]:
        if not text_input.strip():
            return [0.0] * self.vector_dim
        try:
            return self._get_embeddings([text_input])[0]
        except RuntimeError as exc:
            logger.warning("Query embedding unavailable (%s)", type(exc).__name__)
            return [0.0] * self.vector_dim

    def health_status(self) -> Dict[str, Any]:
        base = {
            "collection": self.collection_name,
            "points_count": None,
            "vectors_count": None,
            "embedding_provider": getattr(self, "embedding_provider", "api_key"),
            "embedding_configured": bool(self.client),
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
                if policy["category"].casefold() == str(category_filter).casefold()
            ]
        policies_by_ref = {policy["reference_id"]: policy for policy in policies}

        query_tokens = re.findall(r"[\w.-]+", query.lower())
        query_tokens = [token for token in query_tokens if len(token) > 1]
        token_sets = {
            policy["reference_id"]: re.findall(
                r"[\w.-]+",
                " ".join((
                    policy.get("title", ""),
                    policy.get("category", ""),
                    policy.get("search_text", ""),
                    policy.get("guidance", ""),
                )).lower(),
            )
            for policy in policies
        }
        document_frequency: Dict[str, int] = {}
        for tokens in token_sets.values():
            for token in set(tokens):
                document_frequency[token] = document_frequency.get(token, 0) + 1

        average_length = (
            sum(len(tokens) for tokens in token_sets.values()) / len(token_sets)
            if token_sets else 1.0
        )
        lexical_scores: Dict[str, float] = {}
        document_count = len(token_sets)
        for reference_id, tokens in token_sets.items():
            frequencies: Dict[str, int] = {}
            for token in tokens:
                frequencies[token] = frequencies.get(token, 0) + 1
            score = 0.0
            for token in query_tokens:
                term_frequency = frequencies.get(token, 0)
                if not term_frequency:
                    continue
                inverse_frequency = math.log(
                    1 + (document_count - document_frequency[token] + 0.5)
                    / (document_frequency[token] + 0.5)
                )
                length_normalization = term_frequency + 1.2 * (
                    1 - 0.75 + 0.75 * len(tokens) / max(average_length, 1)
                )
                score += inverse_frequency * (
                    term_frequency * 2.2 / length_normalization
                )
            if score > 0:
                lexical_scores[reference_id] = score

        lexical_order = sorted(lexical_scores, key=lexical_scores.get, reverse=True)
        lexical_ranks = {
            reference_id: rank for rank, reference_id in enumerate(lexical_order, start=1)
        }
        semantic_items: Dict[str, Dict[str, Any]] = {}
        query_vector = self._get_embedding(query[:1500])
        has_vector = bool(query_vector) and any(value != 0.0 for value in query_vector)

        if has_vector and self.qdrant_configured and self.qdrant:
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
                    limit=max(top_k * 4, 12),
                )
                for result in results or []:
                    payload = result.payload or {}
                    reference_id = str(payload.get("ref", ""))
                    policy = policies_by_ref.get(reference_id)
                    if policy:
                        candidate = self._record_to_candidate(policy)
                    else:
                        candidate = {
                            "uuid": str(payload.get("knowledge_id") or result.id),
                            "ref": reference_id or str(result.id),
                            "title": payload.get("title", ""),
                            "clause_type": payload.get("clause_type", "General Provision"),
                            "policy_text": payload.get("policy_text", ""),
                            "guidelines": payload.get("guidelines", ""),
                            "source": payload.get("source", "Knowledge Base"),
                            "text": payload.get("text", ""),
                            "risk_level": payload.get("risk_level", "MEDIUM"),
                        }
                    candidate["semantic_score"] = float(result.score)
                    semantic_items[candidate["ref"]] = candidate
            except Exception as exc:
                logger.warning("Qdrant semantic search failed (%s)", type(exc).__name__)

        semantic_order = sorted(
            semantic_items,
            key=lambda reference_id: semantic_items[reference_id]["semantic_score"],
            reverse=True,
        )
        semantic_ranks = {
            reference_id: rank for rank, reference_id in enumerate(semantic_order, start=1)
        }
        candidate_refs = set(semantic_ranks) | set(lexical_ranks)
        if not candidate_refs:
            return []

        max_lexical_score = max(lexical_scores.values(), default=0.0)
        query_phrase = " ".join(query_tokens)
        reranked = []
        for reference_id in candidate_refs:
            policy = policies_by_ref.get(reference_id)
            candidate = semantic_items.get(reference_id)
            if candidate is None and policy:
                candidate = self._record_to_candidate(policy)
            if not candidate:
                continue
            reciprocal_rank_score = sum(
                1 / (60 + rank)
                for rank in (semantic_ranks.get(reference_id), lexical_ranks.get(reference_id))
                if rank is not None
            )
            normalized_fusion = min(1.0, reciprocal_rank_score / (2 / 61))
            keyword_score = (
                lexical_scores.get(reference_id, 0.0) / max_lexical_score
                if max_lexical_score else 0.0
            )
            phrase_match = bool(
                query_phrase
                and len(query_phrase) > 5
                and query_phrase in candidate["text"].lower()
            )
            rerank_score = (
                normalized_fusion * 0.75
                + keyword_score * 0.20
                + (0.05 if phrase_match else 0.0)
            )
            candidate.update({
                "score": round(rerank_score, 4),
                "rerank_score": round(rerank_score, 4),
                "keyword_score": round(keyword_score, 4),
                "search_method": (
                    "hybrid" if reference_id in semantic_ranks and reference_id in lexical_ranks
                    else "semantic" if reference_id in semantic_ranks
                    else "keyword"
                ),
            })
            reranked.append(candidate)

        reranked.sort(key=lambda item: item["rerank_score"], reverse=True)
        return reranked[:top_k]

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
        self._ensure_collection()

        upserted = 0
        for start in range(0, len(records), batch_size):
            batch = records[start:start + batch_size]
            vectors = self._get_embeddings([record["search_text"] for record in batch])
            points = []
            for record, vector in zip(batch, vectors):
                try:
                    point_id = str(uuid.UUID(record["id"]))
                except (ValueError, AttributeError):
                    point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"tata-legal:{record['reference_id']}"))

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
                    "text": record["search_text"],
                }
                points.append(PointStruct(id=point_id, vector=vector, payload=payload))

            self.qdrant.upsert(
                collection_name=self.collection_name,
                points=points,
                wait=True,
            )
            upserted += len(points)

        return {
            "collection": self.collection_name,
            "source_records": len(records),
            "upserted_points": upserted,
        }

    def upsert_document_knowledge(self, doc_id: str, clauses: List[Dict]):
        return None
