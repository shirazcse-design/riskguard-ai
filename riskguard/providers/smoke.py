"""One traced, paid call that exercises the whole foundation:

    .venv/bin/python -m riskguard.providers.smoke --confirm-paid

Without the flag it only prints the worst-case estimate.
"""

from __future__ import annotations

import argparse
from typing import Literal

from riskguard.config import get_settings
from riskguard.observability.tracing import LangfuseTracer
from riskguard.providers.base import ModelRequest, user_message
from riskguard.providers.foundry import FoundryChatModel
from riskguard.providers.pricing import ModelTier, default_prices
from riskguard.providers.spend import SpendLedger
from riskguard.providers.structured import complete_structured, strict_schema
from riskguard.providers.traced import TracedModel
from riskguard.schemas.common import StrictModel


class SmokeOutput(StrictModel):
    status: Literal["ready"]
    product: str


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    missing = settings.missing_live_keys()
    if missing:
        print(f"Missing settings (names only): {', '.join(missing)}")
        return 1
    model = FoundryChatModel.from_settings(settings, ModelTier.SMALL)
    request = ModelRequest(
        instructions="Reply with status 'ready' and product 'RiskGuard AI'.",
        input_items=[user_message("Foundation check.")],
        max_output_tokens=512,
        purpose="foundation.smoke",
        prompt_version="smoke-v1",
    )
    priced = request.model_copy(update={"output_schema": strict_schema(SmokeOutput)})
    worst = default_prices().cost(ModelTier.SMALL, model.worst_case(priced))
    print(f"Worst case per attempt: ${worst:.5f} (estimate)")
    if not args.confirm_paid:
        print("No call made. Add --confirm-paid to run.")
        return 0

    tracer = LangfuseTracer.from_settings(settings, base_metadata={"harness_version": "foundation"})
    with tracer.trace_attributes(trace_name="foundation-smoke", tags=["smoke", "phase-1"]):
        with tracer.span("foundation-smoke", as_type="agent") as root:
            output, turns = complete_structured(TracedModel(model, tracer), request, SmokeOutput)
            root.update(output=output.model_dump())
            trace_id = tracer.current_trace_id()
    tracer.flush()

    ledger = SpendLedger.from_settings(settings)
    print(f"Output: {output.model_dump()}")
    for turn in turns:
        print(f"Tokens in/out: {turn.usage.input_tokens}/{turn.usage.output_tokens}")
        print(f"Latency: {turn.latency_ms:.0f} ms, estimated cost: ${turn.cost_usd:.6f}")
    print(f"Ledger: ${ledger.committed_usd:.6f} of ${ledger.cap_usd:.2f}")
    print(f"Trace ID: {trace_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
