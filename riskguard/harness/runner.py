"""The agent loop shared by every use case: run caps, parallel tools, one repair, safe stops.

The model proposes; this code decides what runs. It never raises for a model, tool or budget
failure: it returns a stop reason and the caller hands the case to a person.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Any

from pydantic import BaseModel, ValidationError

from riskguard.guardrails.budgets import budget_stop_reason
from riskguard.mcp.tools import RunSession, execute_tool
from riskguard.providers.base import (
    ChatModel,
    ModelCallError,
    ModelRequest,
    tool_output,
    user_message,
)
from riskguard.providers.spend import SpendCapExceeded
from riskguard.schemas.agent_state import BudgetUsage, RunBudget, StopReason
from riskguard.schemas.common import StrictModel

logger = logging.getLogger(__name__)
# v2 checks two more ways an answer can be unusable. v3 lets UC6 hold one bad answer, not all.
HARNESS_VERSION = "harness-v3"


class LoopResult(StrictModel):
    stop_reason: StopReason
    output: Any = None  # validated and verified, or None
    usage: BudgetUsage
    cost_usd: float
    model_calls: int
    repaired: bool = False
    problems: list[str] = []


def run_agent[M: BaseModel](
    model: ChatModel,
    session: RunSession,
    task: str,
    output_type: type[M],
    verify: Callable[[M], list[str]],
    *,
    allowed_tools: frozenset[str],
    budget: RunBudget | None = None,
    purpose: str,
    prompt_version: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    hold: Callable[[M], M | None] | None = None,
) -> LoopResult:
    """`hold` may replace the parts of a failed answer that a person must write instead. What it
    returns goes through the same checks, and the original problems stay on the result."""
    budget, usage = budget or RunBudget(), BudgetUsage()
    items: list[dict[str, Any]] = [user_message(task)]
    started, cost, calls, repaired = clock(), 0.0, 0, False
    problems: list[str] = []

    def stop(reason: StopReason, output: M | None = None) -> LoopResult:
        usage.elapsed_seconds = clock() - started
        return LoopResult(
            stop_reason=reason, output=output, usage=usage, cost_usd=cost, model_calls=calls,
            repaired=repaired, problems=problems,
        )  # fmt: skip

    while True:
        usage.elapsed_seconds = clock() - started
        # Tool calls are checked where they run, so a finished investigation can still answer.
        reason = budget_stop_reason(usage.model_copy(update={"tool_calls": 0}), budget)
        if reason:
            return stop(reason)
        request = ModelRequest(
            instructions="(held in the published agent)", input_items=items,
            max_output_tokens=4000, purpose=purpose, prompt_version=prompt_version,
        )  # fmt: skip
        try:
            turn = model.complete(request)
        except SpendCapExceeded:
            return stop(StopReason.SPEND_CAP)
        except ModelCallError as exc:
            problems = [str(exc)]
            return stop(StopReason.ERROR)
        calls += 1
        cost += turn.cost_usd
        usage.reasoning_steps += 1
        usage.tokens += turn.usage.total
        items = [*items, *turn.output_items]

        if turn.tool_calls:
            if usage.tool_calls + len(turn.tool_calls) > budget.max_tool_calls:
                return stop(StopReason.BUDGET_TOOL_CALLS)
            usage.tool_calls += len(turn.tool_calls)

            def run(call: Any) -> dict[str, Any]:
                name = call.name if call.name in allowed_tools else f"blocked:{call.name}"
                result = execute_tool(session, name, call.arguments, call.call_id)
                view = result.model_dump(
                    mode="json", include={"status", "data", "error"}, exclude_none=True
                )
                return tool_output(call.call_id, json.dumps(view, ensure_ascii=False))

            with ThreadPoolExecutor(max_workers=6) as pool:  # contexts keep spans nested
                jobs = [pool.submit(copy_context().run, run, c) for c in turn.tool_calls]
                items += [job.result() for job in jobs]
            continue

        try:
            output = output_type.model_validate_json(turn.text or "")
            problems = verify(output)
        except ValidationError as exc:
            output = None
            problems = [f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in exc.errors()[:5]]
        if not problems:
            return stop(StopReason.COMPLETED, output)
        if repaired:
            kept = hold(output) if hold and output is not None else None
            if kept is not None and not verify(kept):
                return stop(StopReason.COMPLETED, kept)
            return stop(StopReason.GUARDRAIL_DENIED)
        repaired = True
        items.append(
            user_message(
                "Your answer failed these checks: " + "; ".join(problems[:8]) + ". Fix them using "
                "only sources you retrieved, and return the full corrected answer."
            )
        )
