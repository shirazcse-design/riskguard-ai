"""Embedding cache keyed by content hash, with an optional paid fallback for new text.

    .venv/bin/python -m riskguard.rag.embeddings                  # what is missing, and the cost
    .venv/bin/python -m riskguard.rag.embeddings --confirm-paid   # embed the missing texts

The cache is committed (16-bit floats, synthetic and public text only), so retrieval tests run
offline and give the same answer everywhere.
"""

from __future__ import annotations

import argparse
import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

import numpy as np

from riskguard.config import REPO_ROOT, get_settings

CACHE_FILE = REPO_ROOT / "data/corpus/embeddings.npz"


class EmbeddingUnavailable(RuntimeError):
    pass


class Embedder(Protocol):
    def embed(self, texts: list[str], *, purpose: str = ...) -> list[list[float]]: ...


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm == 0:
        raise ValueError("zero embedding vector")
    return vector / norm


class EmbeddingCache:
    def __init__(self, path: Path = CACHE_FILE, live: Embedder | None = None) -> None:
        self.path, self.live = path, live
        self._vectors: dict[str, np.ndarray] = {}
        if path.exists():
            data = np.load(path, allow_pickle=False)
            self._vectors = dict(zip(data["hashes"].tolist(), data["vectors"], strict=True))

    def missing(self, texts: Iterable[str]) -> list[str]:
        return [t for t in dict.fromkeys(texts) if text_hash(t) not in self._vectors]

    def add(self, texts: list[str], vectors: list[list[float]]) -> None:
        for text, vector in zip(texts, vectors, strict=True):
            self._vectors[text_hash(text)] = np.asarray(vector, dtype=np.float16)

    def save(self) -> None:
        hashes = sorted(self._vectors)
        np.savez_compressed(
            self.path, hashes=np.array(hashes), vectors=np.stack([self._vectors[h] for h in hashes])
        )

    def vector(self, text: str) -> np.ndarray:
        """Unit vector for a text. Uncached text needs the live embedder."""
        key = text_hash(text)
        if key not in self._vectors:
            if self.live is None:
                raise EmbeddingUnavailable("text is not cached and no live embedder is configured")
            try:
                self.add([text], self.live.embed([text], purpose="rag.query"))
            except Exception as exc:
                raise EmbeddingUnavailable(type(exc).__name__) from exc
        return _unit(self._vectors[key].astype(np.float64))


def benchmark_texts() -> list[str]:
    """Chunks under every strategy, the staged NIST text, benchmark and recorded-run queries."""
    from riskguard.harness.recording import recorded_queries
    from riskguard.rag.corpus import build_chunks, chunk_document, load_documents
    from riskguard.rag.queries import load_queries

    chunks = [c for s in ("section", "window-60", "window-120") for c in build_chunks(s)]
    chunks += [
        c for d in load_documents() if d.entry.doc_id == "nist-ai-rmf" for c in chunk_document(d)
    ]
    return list(
        dict.fromkeys(
            [
                *(c.indexed_text for c in chunks),
                *(q.text for q in load_queries()),
                *recorded_queries(),
            ]
        )
    )


def main() -> int:
    from riskguard.providers.foundry import FoundryEmbedder
    from riskguard.providers.pricing import ModelTier, TokenUsage, default_prices

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args()
    cache = EmbeddingCache()
    todo = cache.missing(benchmark_texts())
    worst = default_prices().cost(
        ModelTier.EMBEDDING, TokenUsage(input_tokens=sum(len(t.encode()) + 8 for t in todo))
    )
    print(f"{len(todo)} texts to embed; upper bound ${worst:.4f}")
    if todo and args.confirm_paid:
        embedder = FoundryEmbedder.from_settings(get_settings())
        for start in range(0, len(todo), 100):
            batch = todo[start : start + 100]
            cache.add(batch, embedder.embed(batch, purpose="rag.build_index"))
            cache.save()
        print(f"Embedded {len(todo)} texts.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
