"""Retrieval over a local index (ADR-0004), with abstention when nothing is relevant enough.

The tenant filter runs before scoring, so another tenant's text cannot appear in results, ranks
or term statistics.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from typing import Literal, Protocol

import numpy as np

from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.rag.corpus import SHARED_TENANT, Chunk, build_chunks
from riskguard.rag.embeddings import EmbeddingCache, EmbeddingUnavailable
from riskguard.schemas.common import StrictModel

# Minimum cosine similarity of the best passage, from the development queries in
# docs/reports/phase3-retrieval.md. An initial guess of 0.40 refused too many real questions.
RELEVANCE_THRESHOLD = 0.341
RRF_K = 60


class Hit(StrictModel):
    chunk: Chunk
    rank: int
    score: float
    similarity: float | None = None  # cosine, when embeddings were available


class VectorStore(Protocol):
    """Anything that ranks the chunks a tenant may see. Azure AI Search would implement this."""

    def search(self, query: str, tenant_id: str, k: int) -> list[Hit]: ...


def _tokens(text: str) -> list[str]:
    return [t.rstrip("s") for t in re.findall(r"[a-z0-9]+", text.lower())]


def _visible(chunks: Sequence[Chunk], tenant_id: str) -> list[Chunk]:
    return [c for c in chunks if c.tenant_id in (tenant_id, SHARED_TENANT)]


def _top(pool: list[Chunk], scores: Sequence[float], k: int) -> list[tuple[Chunk, float]]:
    order = sorted(range(len(pool)), key=lambda i: (-scores[i], pool[i].chunk_id))
    return [(pool[i], float(scores[i])) for i in order[:k]]


class KeywordStore:
    """BM25."""

    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self._chunks = chunks

    def search(self, query: str, tenant_id: str, k: int) -> list[Hit]:
        pool = _visible(self._chunks, tenant_id)
        docs = [Counter(_tokens(c.indexed_text)) for c in pool]
        lengths = [d.total() for d in docs]
        average = sum(lengths) / max(1, len(docs))
        frequency = Counter(t for d in docs for t in d)
        scores = []
        for doc, length in zip(docs, lengths, strict=True):
            score = 0.0
            for term in set(_tokens(query)) & set(doc):
                idf = math.log(1 + (len(docs) - frequency[term] + 0.5) / (frequency[term] + 0.5))
                score += (
                    idf * doc[term] * 2.5 / (doc[term] + 1.5 * (0.25 + 0.75 * length / average))
                )
            scores.append(score)
        ranked = [(c, s) for c, s in _top(pool, scores, k) if s > 0]
        return [Hit(chunk=c, rank=n, score=s) for n, (c, s) in enumerate(ranked, 1)]


class LocalVectorStore:
    """Exact cosine search."""

    def __init__(self, chunks: Sequence[Chunk], cache: EmbeddingCache) -> None:
        self._chunks, self._cache = chunks, cache
        self._vectors = {c.chunk_id: cache.vector(c.indexed_text) for c in chunks}

    def search(self, query: str, tenant_id: str, k: int) -> list[Hit]:
        pool = _visible(self._chunks, tenant_id)
        if not pool:
            return []
        scores = np.stack([self._vectors[c.chunk_id] for c in pool]) @ self._cache.vector(query)
        return [
            Hit(chunk=c, rank=n, score=s, similarity=s)
            for n, (c, s) in enumerate(_top(pool, scores.tolist(), k), 1)
        ]


class HybridStore:
    """Reciprocal rank fusion of keyword and vector rankings."""

    def __init__(self, keyword: KeywordStore, vector: LocalVectorStore) -> None:
        self._keyword, self._vector = keyword, vector

    def search(self, query: str, tenant_id: str, k: int) -> list[Hit]:
        vector_hits = self._vector.search(query, tenant_id, 10_000)
        similarity = {h.chunk.chunk_id: h.score for h in vector_hits}
        chunks = {h.chunk.chunk_id: h.chunk for h in vector_hits}
        fused: Counter[str] = Counter()
        for hits in (vector_hits[:20], self._keyword.search(query, tenant_id, 20)):
            for hit in hits:
                fused[hit.chunk.chunk_id] += 1 / (RRF_K + hit.rank)
        ranked = _top([chunks[i] for i in fused], list(fused.values()), k)
        return [
            Hit(chunk=c, rank=n, score=s, similarity=similarity[c.chunk_id])
            for n, (c, s) in enumerate(ranked, 1)
        ]


class RetrievalResult(StrictModel):
    decision: Literal["grounded", "abstain"]
    reason: str
    hits: list[Hit]
    degraded: bool = False  # keyword-only, because embeddings were unavailable


class RagService:
    def __init__(
        self,
        store: VectorStore,
        fallback: VectorStore,
        *,
        threshold: float = RELEVANCE_THRESHOLD,
        tracer: Tracer | None = None,
    ) -> None:
        self._store, self._fallback, self._threshold = store, fallback, threshold
        self._tracer = tracer or NoopTracer()

    @classmethod
    def default(cls, cache: EmbeddingCache | None = None, tracer: Tracer | None = None):
        chunks = build_chunks("section")
        keyword = KeywordStore(chunks)
        vector = LocalVectorStore(chunks, cache or EmbeddingCache())
        # Vector search beat hybrid on the development queries.
        return cls(vector, keyword, tracer=tracer)

    def search(self, query: str, tenant_id: str, k: int = 5) -> RetrievalResult:
        with self._tracer.span(
            "rag.search", as_type="retriever", input={"query": query, "k": k}
        ) as span:
            result = self._search(query, tenant_id, k)
            span.update(
                output={"decision": result.decision, "degraded": result.degraded},
                metadata={
                    "hits": [
                        {
                            "id": h.chunk.chunk_id,
                            "similarity": h.similarity and round(h.similarity, 3),
                        }
                        for h in result.hits
                    ]
                },
            )
            return result

    def _search(self, query: str, tenant_id: str, k: int) -> RetrievalResult:
        degraded = False
        try:
            hits = self._store.search(query, tenant_id, k)
        except EmbeddingUnavailable:
            hits, degraded = self._fallback.search(query, tenant_id, k), True
        if any(h.chunk.tenant_id not in (tenant_id, SHARED_TENANT) for h in hits):
            raise PermissionError("a result from another tenant reached the service")
        if not hits:
            return RetrievalResult(
                decision="abstain", reason="No matching passage.", hits=[], degraded=degraded
            )
        if degraded:
            return RetrievalResult(
                decision="grounded",
                reason="Keyword matches only; relevance could not be checked.",
                hits=hits,
                degraded=True,
            )
        if max(h.similarity or 0 for h in hits) < self._threshold:
            return RetrievalResult(
                decision="abstain", reason="No passage is relevant enough to cite.", hits=[]
            )
        return RetrievalResult(
            decision="grounded", reason=f"{len(hits)} passages from approved sources.", hits=hits
        )
