"""Azure AI Foundry models through the OpenAI Responses API. PAID.

Authentication matches `scripts/test_foundry.py`. SDK retries are off: this module retries
itself, so every attempt passes through the spend ledger.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import openai

from riskguard.config import Settings
from riskguard.providers.base import ModelCallError, ModelRequest, ModelTurn, ToolCallRequest
from riskguard.providers.pricing import ModelTier, PriceTable, TokenUsage, default_prices
from riskguard.providers.spend import SpendLedger

MAX_ATTEMPTS = 3
EMBEDDING_DIMENSIONS = 1536


def build_client(settings: Settings, *, timeout_s: float = 60.0) -> openai.OpenAI:
    if not (settings.azure_openai_endpoint and settings.azure_openai_api_key):
        raise RuntimeError("Azure OpenAI endpoint and key are not configured")
    endpoint = settings.azure_openai_endpoint.rstrip("/")
    if not endpoint.endswith("/openai/v1"):
        endpoint += "/openai/v1"
    return openai.OpenAI(
        api_key=settings.azure_openai_api_key.get_secret_value(),
        base_url=endpoint + "/",
        timeout=timeout_s,
        max_retries=0,
    )


class _PaidCaller:
    def __init__(
        self,
        client: Any,
        ledger: SpendLedger,
        prices: PriceTable | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client, self._ledger, self._sleep = client, ledger, sleep
        self._prices = prices or default_prices()

    def _paid(
        self,
        tier: ModelTier,
        purpose: str,
        worst_case: TokenUsage,
        send: Callable[[], Any],
        read_usage: Callable[[Any], TokenUsage],
    ) -> tuple[Any, TokenUsage, float]:
        """Send with bounded retries. Each attempt holds its own reservation."""
        worst_usd = self._prices.cost(tier, worst_case)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            reservation = self._ledger.reserve(worst_usd, purpose=purpose, tier=tier.value)
            try:
                response = send()
            except openai.APIStatusError as exc:
                if exc.status_code < 500:
                    self._ledger.release(reservation)  # rejected before inference
                retryable, error = exc.status_code in (408, 409, 429) or exc.status_code >= 500, exc
            except openai.APIConnectionError as exc:  # includes timeouts; may have been billed
                retryable, error = True, exc
            else:
                usage = read_usage(response)
                cost = self._prices.cost(tier, usage)
                self._ledger.settle(
                    reservation,
                    cost,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                )
                return response, usage, cost
            if not retryable or attempt == MAX_ATTEMPTS:
                status = getattr(error, "status_code", "no response")
                raise ModelCallError(
                    f"{type(error).__name__} ({status}) after {attempt} attempt(s)"
                ) from None
            self._sleep(2.0 ** (attempt - 1))
        raise AssertionError("unreachable")


def _chat_usage(response: Any) -> TokenUsage:
    usage = response.usage
    details = getattr(usage, "input_tokens_details", None)
    return TokenUsage(
        input_tokens=usage.input_tokens,
        cached_tokens=getattr(details, "cached_tokens", 0) or 0,
        output_tokens=usage.output_tokens,
    )


class FoundryChatModel(_PaidCaller):
    def __init__(
        self, deployment: str, tier: ModelTier, client: Any, ledger: SpendLedger, **kw: Any
    ):
        super().__init__(client, ledger, **kw)
        self.name, self.tier = deployment, tier

    @classmethod
    def from_settings(cls, settings: Settings, tier: ModelTier) -> FoundryChatModel:
        deployment = {
            ModelTier.SMALL: settings.azure_openai_small_model,
            ModelTier.LARGE: settings.azure_openai_large_model,
        }.get(tier)
        if not deployment:
            raise RuntimeError(f"no chat deployment configured for tier {tier}")
        return cls(deployment, tier, build_client(settings), SpendLedger.from_settings(settings))

    def _payload(self, request: ModelRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.name,
            "instructions": request.instructions,
            "input": request.input_items,
            "max_output_tokens": request.max_output_tokens,
            "store": False,
            "include": ["reasoning.encrypted_content"],
        }
        if request.tools:
            payload["tools"] = request.tools
        if request.reasoning_effort:
            payload["reasoning"] = {"effort": request.reasoning_effort}
        if request.output_schema:
            payload["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": request.output_schema_name,
                    "schema": request.output_schema,
                    "strict": True,
                }
            }
        return payload

    def worst_case(self, request: ModelRequest) -> TokenUsage:
        """Upper bound: a token covers at least one UTF-8 byte of the serialized request."""
        size = len(json.dumps(self._payload(request), ensure_ascii=False).encode())
        return TokenUsage(input_tokens=size, output_tokens=request.max_output_tokens)

    def complete(self, request: ModelRequest) -> ModelTurn:
        payload = self._payload(request)
        started = time.perf_counter()
        response, usage, cost = self._paid(
            self.tier,
            request.purpose,
            self.worst_case(request),
            lambda: self._client.responses.create(**payload),
            _chat_usage,
        )
        calls = [
            ToolCallRequest(call_id=item.call_id, name=item.name, arguments=item.arguments)
            for item in response.output
            if item.type == "function_call"
        ]
        return ModelTurn(
            text=response.output_text or None,
            tool_calls=calls,
            output_items=[item.model_dump(exclude_none=True) for item in response.output],
            usage=usage,
            latency_ms=(time.perf_counter() - started) * 1000,
            cost_usd=cost,
            truncated=response.status == "incomplete",
        )


class FoundryEmbedder(_PaidCaller):
    def __init__(self, deployment: str, client: Any, ledger: SpendLedger, **kw: Any) -> None:
        super().__init__(client, ledger, **kw)
        self.name, self.tier = deployment, ModelTier.EMBEDDING

    @classmethod
    def from_settings(cls, settings: Settings) -> FoundryEmbedder:
        if not settings.azure_openai_embedding_model:
            raise RuntimeError("no embedding deployment configured")
        return cls(
            settings.azure_openai_embedding_model,
            build_client(settings),
            SpendLedger.from_settings(settings),
        )

    def embed(self, texts: list[str], *, purpose: str = "rag.embed") -> list[list[float]]:
        if not texts:
            return []
        response, _, _ = self._paid(
            self.tier,
            purpose,
            TokenUsage(input_tokens=sum(len(text.encode()) + 8 for text in texts)),
            lambda: self._client.embeddings.create(model=self.name, input=texts),
            lambda r: TokenUsage(input_tokens=r.usage.prompt_tokens),
        )
        vectors = [d.embedding for d in sorted(response.data, key=lambda d: d.index)]
        if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
            raise ModelCallError("unexpected embedding count or dimensions")
        return vectors
