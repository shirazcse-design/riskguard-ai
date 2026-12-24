"""Shared plumbing for paid evaluation batches: resume, a few workers, one batch at a time."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from riskguard.agents.foundry import FoundryAgent
from riskguard.agents.specs import AgentSpec
from riskguard.config import get_settings
from riskguard.guardrails.authorization import Principal, RequestContext, Role
from riskguard.harness.agent_run import PAID_RUN_LOCK
from riskguard.observability.tracing import LangfuseTracer
from riskguard.providers.base import ModelCallError
from riskguard.providers.spend import SpendCapExceeded, SpendLedger
from riskguard.schemas.risk import CaseFile
from riskguard.store import Store

WORKERS = 3
OUTAGES = ("RateLimitError", "APIConnectionError", "APITimeoutError", "InternalServerError")
RETRY_WAITS = (15.0, 40.0)  # seconds; the deployments limit tokens per minute


class Outage(RuntimeError):
    """The service failed, so the run says nothing about the agent and must not be scored."""


def outage(row: dict[str, Any]) -> str | None:
    result = row.get("result", row)
    if result.get("stop_reason") != "ERROR":
        return None
    problems = " ".join(result.get("problems") or ["unknown error"])
    return problems if problems == "unknown error" or problems.startswith(OUTAGES) else None


def read_rows(path: Path) -> list[dict[str, Any]]:
    """Saved rows without service outages, which stay in the file but are never scored."""
    lines = path.read_text().splitlines() if path.exists() else []
    return [row for row in map(json.loads, lines) if not outage(row)]


def _attempt[T](run: Callable[[T], dict[str, Any]], job: T) -> dict[str, Any]:
    for wait in (*RETRY_WAITS, None):
        try:
            row = run(job)
            problem = outage(row)
        except ModelCallError as exc:
            if not str(exc).startswith(OUTAGES):
                raise
            problem = str(exc)
        if problem is None:
            return row
        if wait is not None:
            time.sleep(wait)
    raise Outage(problem)


class Live:
    """Foundry agents and a tracer in Langfuse's `test` environment.

    Evaluation runs keep the `foundry-agent` tag but never mix with the app's health numbers.
    """

    def __init__(self) -> None:
        self.settings = get_settings()
        test = self.settings.model_copy(update={"environment": "test"})
        self.tracer = LangfuseTracer.from_settings(test)
        self._agents: dict[str, FoundryAgent] = {}

    def agent(self, spec: AgentSpec) -> FoundryAgent:
        if spec.name not in self._agents:
            self._agents[spec.name] = FoundryAgent.from_settings(self.settings, spec)
        return self._agents[spec.name]


def store_with(*files: CaseFile) -> Store:
    store = Store()
    for file in files:
        store.add_case(file)
    return store


def simulated_leader(case_id: str) -> RequestContext:
    """Approves inside a throwaway store only. Never recorded as a human decision."""
    leader = Principal("simulated-reviewer", "tenant-acme", Role.GRC_LEADER, frozenset({case_id}))
    return RequestContext(leader, case_id, "evaluation")


def run_batch[T](
    path: Path, jobs: Sequence[tuple[str, T]], run: Callable[[T], dict[str, Any]], *,
    estimate_usd: float, confirm: bool,
) -> list[dict[str, Any]]:  # fmt: skip
    """Run the jobs not yet in `path`. Every row is saved as soon as it is finished."""
    done = {r["name"] for r in read_rows(path)}
    todo = [(name, job) for name, job in jobs if name not in done]
    left = SpendLedger.from_settings(get_settings()).remaining_usd
    cost = estimate_usd * len(todo) / max(1, len(jobs))
    print(f"{path.stem}: {len(todo)} of {len(jobs)} to do, about ${cost:.2f}; ${left:.2f} left.")
    if not todo or not confirm:
        return read_rows(path)
    if cost > left:
        raise SpendCapExceeded("the estimate is above what is left of the cap")
    path.parent.mkdir(parents=True, exist_ok=True)
    with (
        PAID_RUN_LOCK,
        path.open("a") as out,
        ThreadPoolExecutor(WORKERS) as pool,
    ):
        futures = {pool.submit(_attempt, run, job): name for name, job in todo}
        for future in as_completed(futures):
            name = futures[future]
            try:
                row = {"name": name, **future.result()}
            except SpendCapExceeded:
                raise
            except Exception as exc:  # reported and left to do, never counted as a result
                print(f"{name}: not saved, {type(exc).__name__}: {str(exc)[:200]}", flush=True)
                continue
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
    return read_rows(path)
