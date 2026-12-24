"""Retrieval benchmark: chunking x retriever, plus LLM reranking, with abstention.

    .venv/bin/python -m riskguard.evals.rag_benchmark                 # offline
    .venv/bin/python -m riskguard.evals.rag_benchmark --paid          # estimate for reranking
    .venv/bin/python -m riskguard.evals.rag_benchmark --paid --confirm-paid

The threshold and the configuration are chosen on development queries, then reported on the
calibration queries. Locked queries are not loaded.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np

from riskguard.config import REPO_ROOT, get_settings
from riskguard.evals.metrics import wilson_interval
from riskguard.rag.corpus import SHARED_TENANT, build_chunks
from riskguard.rag.embeddings import EmbeddingCache
from riskguard.rag.queries import RagQuery, load_queries
from riskguard.rag.retrieval import (
    RELEVANCE_THRESHOLD,
    Hit,
    HybridStore,
    KeywordStore,
    LocalVectorStore,
)
from riskguard.schemas.evaluation import DatasetSplit

TENANT = "tenant-acme"
REPORT = REPO_ROOT / "docs/reports/phase3-retrieval"
PAID_FILE = REPO_ROOT / "data/eval/phase3_rerank.json"
STRATEGIES = ("section", "window-60", "window-120")


def covered(hit: Hit) -> set[str]:
    return {f"{hit.chunk.doc_id}#{s}" for s in hit.chunk.sections}


def query_metrics(query: RagQuery, hits: list[Hit]) -> dict[str, float]:
    relevant = set(query.relevant)

    def recall(k: int) -> float:
        found = set().union(*(covered(h) for h in hits[:k])) if hits[:k] else set()
        return len(found & relevant) / len(relevant)

    first = next((n for n, h in enumerate(hits, 1) if covered(h) & relevant), None)
    useful = sum(bool(covered(h) & relevant) for h in hits[:5])
    return {
        "recall@3": recall(3),
        "recall@5": recall(5),
        "recall@10": recall(10),
        "mrr": 1 / first if first else 0.0,
        "precision@5": useful / len(hits[:5]) if hits else 0.0,
        "words@5": sum(len(h.chunk.text.split()) for h in hits[:5]),
        "hit@5": float(useful > 0),
    }


def summarize(rows: list[dict[str, float]]) -> dict[str, float]:
    return {k: statistics.fmean(r[k] for r in rows) for k in rows[0]}


def choose_threshold(answerable: list[float], unanswerable: list[float]) -> float:
    """Midpoint that best separates the two groups by balanced accuracy."""
    values = sorted({*answerable, *unanswerable})
    cuts = [(a + b) / 2 for a, b in zip(values, values[1:], strict=False)]

    def balanced(cut: float) -> tuple[float, float]:
        kept = np.mean([s >= cut for s in answerable])
        refused = np.mean([s < cut for s in unanswerable])
        return float(kept + refused), -cut  # on ties prefer the lower cut, which abstains less

    return round(max(cuts, key=balanced), 3)


def stores(strategy: str, cache: EmbeddingCache) -> dict[str, Any]:
    chunks = build_chunks(strategy)
    keyword, vector = KeywordStore(chunks), LocalVectorStore(chunks, cache)
    return {"keyword": keyword, "vector": vector, "hybrid": HybridStore(keyword, vector)}


def run() -> dict[str, Any]:
    cache = EmbeddingCache()
    queries = load_queries(include_locked=False)
    by_split = {
        s.value: [q for q in queries if q.split is s]
        for s in (DatasetSplit.DEVELOPMENT, DatasetSplit.CALIBRATION)
    }
    arms: dict[str, Any] = {}
    leaks = 0
    for strategy in STRATEGIES:
        for name, store in stores(strategy, cache).items():
            result: dict[str, Any] = {}
            for split, items in by_split.items():
                rows, timings = [], []
                for q in items:
                    started = time.perf_counter()
                    hits = store.search(q.text, TENANT, 10)
                    timings.append((time.perf_counter() - started) * 1000)
                    leaks += sum(h.chunk.tenant_id not in (TENANT, SHARED_TENANT) for h in hits)
                    if q.relevant:
                        rows.append({**query_metrics(q, hits), "_kind": q.kind == "paraphrase"})
                paraphrase = [r["recall@5"] for r in rows if r["_kind"]]
                for r in rows:
                    del r["_kind"]
                result[split] = {
                    **summarize(rows),
                    "recall@5_paraphrase": statistics.fmean(paraphrase),
                    "n": len(rows),
                    "p95_ms": float(np.percentile(timings, 95)),
                }
            arms[f"{strategy} / {name}"] = result

    vector = stores("section", cache)["vector"]

    def best(q: RagQuery) -> float:
        return vector.search(q.text, TENANT, 1)[0].score

    scores = {
        split: ([best(q) for q in items if q.relevant], [best(q) for q in items if not q.relevant])
        for split, items in by_split.items()
    }
    chosen = choose_threshold(*scores["development"])
    abstention = {"threshold_from_development": chosen, "threshold_in_use": RELEVANCE_THRESHOLD}
    for split, (answerable, unanswerable) in scores.items():
        abstention[split] = {
            "answered": sum(s >= RELEVANCE_THRESHOLD for s in answerable),
            "n_answerable": len(answerable),
            "refused": sum(s < RELEVANCE_THRESHOLD for s in unanswerable),
            "n_unanswerable": len(unanswerable),
        }
    return {
        "chunks": {s: len(build_chunks(s)) for s in STRATEGIES},
        "arms": arms,
        "abstention": abstention,
        "tenant_leaks": leaks,
        "rerank": rerank_section(by_split) if PAID_FILE.exists() else None,
    }


def rerank_section(by_split: dict[str, list[RagQuery]]) -> dict[str, Any]:
    saved = json.loads(PAID_FILE.read_text())
    chunks = {c.chunk_id: c for c in build_chunks("section")}
    out: dict[str, Any] = {"model": saved["model"], "cost_usd": saved["cost_usd"]}
    out["p95_ms"] = float(np.percentile([r["latency_ms"] for r in saved["results"].values()], 95))
    for split, items in by_split.items():
        rows, refused = [], 0
        for q in items:
            ids = saved["results"][q.query_id]["ids"]
            hits = [Hit(chunk=chunks[i], rank=n, score=0) for n, i in enumerate(ids, 1)]
            if q.relevant:
                rows.append(query_metrics(q, hits))
            else:
                refused += not hits
        out[split] = {
            **summarize(rows),
            "n": len(rows),
            "refused": refused,
            "n_unanswerable": sum(not q.relevant for q in items),
        }
    return out


def run_paid(confirm: bool) -> None:
    from riskguard.observability.tracing import LangfuseTracer
    from riskguard.providers.foundry import FoundryChatModel
    from riskguard.providers.pricing import ModelTier, default_prices
    from riskguard.providers.traced import TracedModel
    from riskguard.rag.rerank import PROMPT_VERSION, rerank, rerank_request

    settings = get_settings()
    model = FoundryChatModel.from_settings(settings, ModelTier.SMALL)
    store = stores("section", EmbeddingCache())["hybrid"]
    work = [(q, store.search(q.text, TENANT, 10)) for q in load_queries(include_locked=False)]
    worst = sum(
        default_prices().cost(ModelTier.SMALL, model.worst_case(rerank_request(q.text, hits)))
        for q, hits in work
    )
    print(f"{len(work)} small-model calls; upper bound about ${worst:.3f}")
    if not confirm:
        print("Nothing sent. Add --confirm-paid to run.")
        return
    tracer = LangfuseTracer.from_settings(settings)
    traced = TracedModel(model, tracer)
    with ThreadPoolExecutor(6) as pool:
        ranked = list(pool.map(lambda item: rerank(traced, item[0].text, item[1]), work))
    tracer.flush()
    PAID_FILE.write_text(
        json.dumps(
            {
                "model": model.name,
                "prompt_version": PROMPT_VERSION,
                "cost_usd": sum(cost for _, cost, _ in ranked),
                "results": {
                    q.query_id: {"ids": [h.chunk.chunk_id for h in hits], "latency_ms": ms}
                    for (q, _), (hits, _, ms) in zip(work, ranked, strict=True)
                },
            },
            indent=1,
        )
        + "\n"
    )


def render(result: dict[str, Any]) -> str:
    n = {s: result["arms"]["section / hybrid"][s]["n"] for s in ("development", "calibration")}
    lines = [
        "# Phase 3 retrieval benchmark",
        "",
        f"{result['chunks']['section']} sections from approved documents, small enough that the "
        "task is easy. "
        f"Answerable queries: {n['development']} development, {n['calibration']} calibration. "
        "Queries and relevance labels were written by the same author as the corpus and have not "
        "been checked by a person. Locked queries were not used.",
        "",
        "| Chunking / retriever | Dev R@5 | Dev MRR | Cal R@3 | Cal R@5 | Cal R@5 paraphrase "
        "| Cal MRR | Cal precision@5 | Words in top 5 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, arm in result["arms"].items():
        d, c = arm["development"], arm["calibration"]
        lines.append(
            f"| {name} | {d['recall@5']:.2f} | {d['mrr']:.2f} | {c['recall@3']:.2f} | "
            f"{c['recall@5']:.2f} | {c['recall@5_paraphrase']:.2f} | {c['mrr']:.2f} | "
            f"{c['precision@5']:.2f} | {c['words@5']:.0f} |"
        )
    r = result["rerank"]
    if r:
        d, c = r["development"], r["calibration"]
        lines += [
            f"| section / hybrid + LLM rerank | {d['recall@5']:.2f} | {d['mrr']:.2f} | "
            f"{c['recall@3']:.2f} | {c['recall@5']:.2f} | | {c['mrr']:.2f} | "
            f"{c['precision@5']:.2f} | {c['words@5']:.0f} |",
            "",
            f"Reranking (`{r['model']}`) cost an estimated ${r['cost_usd']:.4f} for all queries "
            f"and adds p95 {r['p95_ms']:.0f} ms per search. It returned nothing for "
            f"{d['refused']}/{d['n_unanswerable']} development and "
            f"{c['refused']}/{c['n_unanswerable']} calibration questions that have no answer.",
        ]
    else:
        lines += ["", "LLM reranking: **not measured yet**."]
    hits = round(result["arms"]["section / vector"]["calibration"]["hit@5"] * n["calibration"])
    low, high = wilson_interval(hits, n["calibration"])
    a = result["abstention"]
    lines += [
        "",
        f"The service uses section chunks and vector search, chosen on development "
        f"queries. There, {hits} of {n['calibration']} calibration queries "
        f"had a relevant passage in the top 5 (95% CI {low:.2f}–{high:.2f}).",
        "",
        "## Abstention",
        "",
        f"The service answers only if the best passage has similarity of at least "
        f"{a['threshold_in_use']} (development data suggests {a['threshold_from_development']}).",
        "",
        "| Split | Answerable queries answered | Unanswerable queries refused |",
        "|---|---|---|",
    ]
    for split in ("development", "calibration"):
        s = a[split]
        lines.append(
            f"| {split} | {s['answered']}/{s['n_answerable']} | "
            f"{s['refused']}/{s['n_unanswerable']} |"
        )
    lines += ["", f"Results from another tenant: {result['tenant_leaks']}.", ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args()
    if args.paid:
        run_paid(args.confirm_paid)
        if not args.confirm_paid:
            return 0
    result = run()
    REPORT.with_suffix(".json").write_text(json.dumps(result, indent=1) + "\n")
    REPORT.with_suffix(".md").write_text(render(result))
    print(render(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
