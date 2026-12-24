"""LLM reranking of hybrid results. PAID with a Foundry model.

The model only orders and filters passages it was given: unknown IDs are dropped, and an empty
answer means nothing is relevant.
"""

from __future__ import annotations

from riskguard.config import REPO_ROOT
from riskguard.providers.base import ChatModel, ModelRequest, user_message
from riskguard.providers.structured import complete_structured
from riskguard.rag.retrieval import Hit
from riskguard.schemas.common import StrictModel

PROMPT_VERSION = "rerank.v1"


class Ranking(StrictModel):
    relevant_ids: list[str]


def rerank_request(query: str, hits: list[Hit]) -> ModelRequest:
    passages = "\n".join(f'<passage id="{h.chunk.chunk_id}">{h.chunk.text}</passage>' for h in hits)
    return ModelRequest(
        instructions=(REPO_ROOT / "riskguard/prompts" / f"{PROMPT_VERSION}.md").read_text(),
        input_items=[user_message(f"<question>{query}</question>\n{passages}")],
        max_output_tokens=600,
        reasoning_effort="low",
        purpose="rag.rerank",
        prompt_version=PROMPT_VERSION,
    )


def rerank(model: ChatModel, query: str, hits: list[Hit]) -> tuple[list[Hit], float, float]:
    """Return (relevant hits in order, cost in USD, latency in ms)."""
    output, turns = complete_structured(model, rerank_request(query, hits), Ranking)
    by_id = {h.chunk.chunk_id: h for h in hits}
    ordered = [by_id[i] for i in dict.fromkeys(output.relevant_ids) if i in by_id]
    ranked = [h.model_copy(update={"rank": n}) for n, h in enumerate(ordered, 1)]
    return ranked, sum(t.cost_usd for t in turns), sum(t.latency_ms for t in turns)
