"""Provider-neutral model interface.

Calls are stateless: the harness owns the conversation and sends it in full each turn. That
keeps checkpoints complete, makes the worst-case cost computable before a call, and means no
conversation is stored on the provider side.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import Field

from riskguard.providers.pricing import ModelTier, TokenUsage
from riskguard.schemas.common import StrictModel


class ModelRequest(StrictModel):
    instructions: str
    input_items: list[dict[str, Any]] = Field(min_length=1)
    tools: list[dict[str, Any]] = []
    output_schema: dict[str, Any] | None = None
    output_schema_name: str = "output"
    max_output_tokens: int = Field(default=2000, ge=16, le=16_000)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    purpose: str = "unspecified"  # spend-ledger and trace label, for example "uc1.assess"
    prompt_version: str | None = None


class ToolCallRequest(StrictModel):
    call_id: str
    name: str
    arguments: str  # raw JSON text from the model: untrusted


class ModelTurn(StrictModel):
    text: str | None = None
    tool_calls: list[ToolCallRequest] = []
    # Items to append to `input_items` for the next turn (opaque provider data).
    output_items: list[dict[str, Any]] = []
    usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: float = Field(default=0.0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)
    truncated: bool = False


class ChatModel(Protocol):
    name: str
    tier: ModelTier

    def complete(self, request: ModelRequest) -> ModelTurn: ...


class ModelCallError(RuntimeError):
    """A model call failed after bounded retries. The message never contains request content."""


def user_message(text: str) -> dict[str, Any]:
    return {"role": "user", "content": text}


def tool_output(call_id: str, output: str) -> dict[str, Any]:
    return {"type": "function_call_output", "call_id": call_id, "output": output}
