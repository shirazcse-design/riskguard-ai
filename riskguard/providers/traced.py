"""Adds a Langfuse generation to any chat model: latency, tokens, estimated cost and errors."""

from __future__ import annotations

import json

from riskguard.observability.redaction import content_ref
from riskguard.observability.tracing import Tracer
from riskguard.providers.base import ChatModel, ModelRequest, ModelTurn
from riskguard.providers.pricing import PriceTable, default_prices


class TracedModel:
    def __init__(self, inner: ChatModel, tracer: Tracer, prices: PriceTable | None = None) -> None:
        self._inner, self._tracer = inner, tracer
        self._prices = prices or default_prices()
        self.name, self.tier = inner.name, inner.tier

    def complete(self, request: ModelRequest) -> ModelTurn:
        # Inputs carry vendor evidence, so only their hash and size are traced.
        conversation = json.dumps(request.input_items, sort_keys=True, default=str)
        with self._tracer.span(
            request.purpose,
            as_type="generation",
            model=self.name,
            input={"items": len(request.input_items), **content_ref(conversation)},
            metadata={
                "model_tier": self.tier.value,
                "prompt_version": request.prompt_version,
                "price_version": self._prices.version,
                "cost_is_estimate": True,
            },
        ) as span:
            turn = self._inner.complete(request)
            cached = min(turn.usage.cached_tokens, turn.usage.input_tokens)
            costs = self._prices.breakdown(self.tier, turn.usage)
            billed = turn.cost_usd > 0  # scripted and replayed turns cost nothing
            span.update(
                output={
                    "text": turn.text,
                    "tool_calls": [{"name": c.name, "args": c.arguments} for c in turn.tool_calls],
                },
                usage_details={
                    "input": turn.usage.input_tokens - cached,
                    "input_cached": cached,
                    "output": turn.usage.output_tokens,
                    "total": turn.usage.total,
                },
                cost_details=costs if billed else dict.fromkeys(costs, 0.0),
                metadata={"provider_latency_ms": round(turn.latency_ms, 1)},
            )
            if turn.truncated:
                span.update(level="WARNING", status_message="output truncated at the token limit")
            return turn
