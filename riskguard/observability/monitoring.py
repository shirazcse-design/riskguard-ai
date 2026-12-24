"""Agent monitoring in Langfuse: one dashboard and a health check over live runs.

    .venv/bin/python -m riskguard.observability.monitoring            # health check, last 7 days
    .venv/bin/python -m riskguard.observability.monitoring --setup    # create the dashboard once

The health check exits with 1 when a limit is broken, so a scheduler can alert on it. It reads
every run tagged `foundry-agent`, so new agents are covered without changes here.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from riskguard.config import get_settings
from riskguard.schemas.common import StrictModel

DASHBOARD = "RiskGuard agents"
TAG = {
    "column": "tags", "operator": "any of", "type": "arrayOptions", "value": ["foundry-agent"]
}  # fmt: skip
# Published agents share this name prefix, so nested steps are never counted as runs.
AGENTS = {"column": "name", "operator": "starts with", "type": "string", "value": "riskguard-"}
# Evaluation runs are traced in the `test` environment, so they never move the app's numbers.
ENVIRONMENT = {
    "column": "environment", "operator": "=", "type": "string", "value": "development"
}  # fmt: skip
CHECKS = (
    "reached_human_review", "output_verified", "no_repair_needed", "tools_ok", "tier_not_lowered",
)  # fmt: skip


class Limit(StrictModel):
    name: str
    value: float | None
    limit: float
    at_least: bool

    @property
    def ok(self) -> bool:
        if self.value is None:
            return False
        return self.value >= self.limit if self.at_least else self.value <= self.limit


class Health(StrictModel):
    days: int
    runs: int
    limits: list[Limit]
    tokens: int
    cost_usd: float
    problems: dict[str, int]  # observation name -> warnings and errors

    @property
    def healthy(self) -> bool:
        return self.runs > 0 and all(limit.ok for limit in self.limits)


def _query(client: Any, view: str, dimensions: list[str], metrics: list[tuple[str, str]],
           days: int, *filters: dict[str, Any]) -> list[dict[str, Any]]:  # fmt: skip
    now = datetime.now(UTC)
    query = {
        "view": view,
        "dimensions": [{"field": d} for d in dimensions],
        "metrics": [{"measure": m, "aggregation": a} for m, a in metrics],
        "filters": [TAG, ENVIRONMENT, *filters],
        "fromTimestamp": (now - timedelta(days=days)).isoformat(),
        "toTimestamp": (now + timedelta(minutes=5)).isoformat(),
    }
    rows = client.api.metrics.metrics(query=json.dumps(query)).data
    return [r if isinstance(r, dict) else r.model_dump() for r in rows]


def health(client: Any, days: int = 7) -> Health:
    runs = _query(
        client, "observations", [], [("count", "count"), ("latency", "p95")], days, AGENTS
    )
    usage = _query(client, "observations", [], [("totalCost", "sum"), ("totalTokens", "sum")], days)
    scores = {
        r["name"]: float(r["avg_value"])
        for r in _query(client, "scores-numeric", ["name"], [("value", "avg")], days)
    }
    levels = _query(client, "observations", ["name", "level"], [("count", "count")], days)
    count = int(runs[0]["count_count"]) if runs else 0
    p95 = float(runs[0]["p95_latency"]) / 1000 if count else None
    cost = float(usage[0]["sum_totalCost"] or 0) if usage else 0.0
    return Health(
        days=days,
        runs=count,
        limits=[
            Limit(name="p95 seconds (PRD target)", value=p95, limit=45, at_least=False),
            Limit(
                name="cost per run (USD)", value=cost / count if count else None, limit=0.05,
                at_least=False,
            ),
            Limit(
                name="reached human review", value=scores.get("reached_human_review"), limit=0.9,
                at_least=True,
            ),
            Limit(name="tool calls all ok", value=scores.get("tools_ok"), limit=0.9, at_least=True),
            Limit(
                name="tier never lowered", value=scores.get("tier_not_lowered"), limit=1.0,
                at_least=True,
            ),
        ],
        tokens=int(float(usage[0]["sum_totalTokens"] or 0)) if usage else 0,
        cost_usd=cost,
        problems={
            r["name"]: int(r["count_count"]) for r in levels if r["level"] in ("WARNING", "ERROR")
        },
    )  # fmt: skip


def widgets() -> list[dict[str, Any]]:
    """Chart definitions, in display order."""
    problems = {
        "column": "level", "operator": "any of", "type": "stringOptions",
        "value": ["WARNING", "ERROR"],
    }  # fmt: skip
    checks = {
        "column": "name", "operator": "any of", "type": "stringOptions", "value": list(CHECKS)
    }  # fmt: skip
    rows = [
        ("Agent runs", "observations", "NUMBER", [], [("count", "count")], [AGENTS]),
        ("Agent p95 latency (ms)", "observations", "NUMBER", [], [("latency", "p95")], [AGENTS]),
        ("Estimated cost (USD)", "observations", "NUMBER", [], [("totalCost", "sum")], []),
        ("Check pass rate (1 = all runs)", "scores-numeric", "HORIZONTAL_BAR", ["name"],
         [("value", "avg")], [checks]),
        ("Warnings and errors by step", "observations", "HORIZONTAL_BAR", ["name"],
         [("count", "count")], [problems]),
        ("Runs by agent version", "observations", "BAR_TIME_SERIES", ["version"],
         [("count", "count")], [AGENTS]),
        ("Cost by model (USD)", "observations", "BAR_TIME_SERIES", ["providedModelName"],
         [("totalCost", "sum")], []),
        ("Tokens by model", "observations", "LINE_TIME_SERIES", ["providedModelName"],
         [("totalTokens", "sum")], []),
        ("p95 latency by step (ms)", "observations", "HORIZONTAL_BAR", ["name"],
         [("latency", "p95")], []),
    ]  # fmt: skip
    return [
        {
            "name": f"RiskGuard: {name}",
            "view": view,
            "chart_type": chart,
            "dimensions": [{"field": d} for d in dimensions],
            "metrics": [{"measure": m, "agg": a} for m, a in metrics],
            "filters": [TAG, *filters],
        }
        for name, view, chart, dimensions, metrics, filters in rows
    ]


def setup_dashboard(client: Any) -> tuple[str, bool]:
    """Create the dashboard unless it exists. Returns (id, created)."""
    from langfuse.api.unstable.dashboard_widgets import (
        DashboardWidgetDimension,
        DashboardWidgetFilter,
        DashboardWidgetMetric,
    )
    from langfuse.api.unstable.dashboards import CreateDashboardPlacementRequest_Widget

    api = client.api.unstable
    existing = next((d for d in api.dashboards.list(limit=100).data if d.name == DASHBOARD), None)
    if existing:
        return existing.id, False
    dashboard = api.dashboards.create(
        name=DASHBOARD, description="Live RiskGuard agent runs. Costs are estimates."
    )
    for n, spec in enumerate(widgets()):
        widget = api.dashboard_widgets.create(
            name=spec["name"],
            view=spec["view"],
            chart_type=spec["chart_type"],
            dimensions=[DashboardWidgetDimension(**d) for d in spec["dimensions"]],
            metrics=[DashboardWidgetMetric(**m) for m in spec["metrics"]],
            filters=[DashboardWidgetFilter(**f) for f in spec["filters"]],
        )
        api.dashboards.add_placement(
            dashboard.id,
            request=CreateDashboardPlacementRequest_Widget(
                widget_id=widget.id, x=(n % 3) * 4, y=(n // 3) * 5, width=4, height=5
            ),
        )
    return dashboard.id, True


def render(result: Health) -> str:
    lines = [f"{result.runs} agent runs in {result.days} days, {result.tokens:,} tokens, "
             f"about ${result.cost_usd:.3f}"]  # fmt: skip
    for limit in result.limits:
        value = "not measured" if limit.value is None else f"{limit.value:.3g}"
        sign = ">=" if limit.at_least else "<="
        verdict = "ok" if limit.ok else "ALERT"
        lines.append(f"  {verdict:5} {limit.name}: {value} (limit {sign} {limit.limit:g})")
    if result.problems:
        lines.append(f"  Steps with warnings or errors: {result.problems}")
    if 0 < result.runs < 20:
        lines.append("  Fewer than 20 runs: rates and p95 are rough.")
    return "\n".join(lines)


def main() -> int:
    from riskguard.observability.tracing import LangfuseTracer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true")
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    client = LangfuseTracer.from_settings(get_settings()).client
    if args.setup:
        dashboard_id, created = setup_dashboard(client)
        print(
            f"Dashboard '{DASHBOARD}' {'created' if created else 'already exists'}: {dashboard_id}"
        )
        return 0
    result = health(client, args.days)
    print(render(result))
    return 0 if result.healthy else 1


if __name__ == "__main__":
    raise SystemExit(main())
