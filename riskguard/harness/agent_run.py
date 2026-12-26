"""One traced agent run that ends in a draft waiting for a person. Shared by UC5 and UC6.

The caller supplies the task, the checks and a `build` step that turns verified output into the
record a reviewer sees. Saving the record and requesting approval commit together.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel

from riskguard.agents.specs import AgentSpec
from riskguard.guardrails.approval import apply_review_action
from riskguard.harness.recording import RecordingModel
from riskguard.harness.runner import HARNESS_VERSION, run_agent
from riskguard.mcp.tools import SERVER_VERSION, RunSession
from riskguard.providers.base import ChatModel
from riskguard.providers.traced import TracedModel
from riskguard.schemas.agent_state import RunBudget, StopReason
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.review import ApprovalRecord, ReviewAction, ReviewState
from riskguard.schemas.tools import ToolStatus

Mode = Literal["live", "replay", "scripted"]
# Every paid agent run in this process shares one lock: never two paid runs at once.
PAID_RUN_LOCK = threading.Lock()


class AlreadyInReview(ValueError):
    """A person must decide the waiting draft first."""


class AgentRun(StrictModel):
    use_case: str
    run_id: Identifier
    case_id: Identifier  # what the run was scoped to: a case or a questionnaire
    stop_reason: StopReason
    problems: list[str] = []
    draft_id: Identifier | None = None  # the record sent for review
    agent_name: str
    agent_version: str
    model: str
    tool_calls: int
    model_calls: int
    tokens: int
    cost_usd: float
    seconds: float
    trace_id: str | None = None
    mode: Mode
    requested_by: Identifier | None = None


class ReviewItem(StrictModel):
    """What `build` returns: the record to store and the approval to request."""

    kind: str
    body: str
    approval: ApprovalRecord


def refuse_if_waiting(session: RunSession, kind: str) -> None:
    store, context = session.store, session.context
    for record in store.list_approvals(context.principal.tenant_id, context.case_id):
        if record.subject_type.value == kind and record.state is ReviewState.PENDING_REVIEW:
            raise AlreadyInReview("a draft is already waiting for review")


def run_for_review[M: BaseModel](
    model: ChatModel,
    session: RunSession,
    spec: AgentSpec,
    task: str,
    verify: Callable[[M], list[str]],
    build: Callable[[M, str], ReviewItem],
    *,
    agent_version: str,
    requested_by: str | None,
    mode: Mode,
    budget: RunBudget | None = None,
    hold: Callable[[M], M | None] | None = None,
) -> AgentRun:
    context, tracer, store = session.context, session.tracer, session.store
    scope, tenant = context.case_id or "", context.principal.tenant_id
    run_id = f"run-{uuid4().hex[:12]}"
    versions = {
        "use_case": spec.use_case, "case_id": scope, "run_id": run_id,
        "foundry_agent": spec.name, "foundry_agent_version": agent_version,
        "prompt_version": spec.prompt_version, "harness_version": HARNESS_VERSION,
        "tools_version": SERVER_VERSION,
    }  # fmt: skip
    with (
        tracer.trace_attributes(
            trace_name=f"{spec.use_case}.{spec.name.removeprefix('riskguard-')}",
            session_id=scope,
            tags=[spec.use_case, "foundry-agent"],
            metadata=versions,
            version=f"{spec.name}:{agent_version}",
        ),
        tracer.span(
            spec.name, as_type="agent", input={"case_id": scope}, metadata=versions
        ) as root,
    ):
        trace_id = tracer.current_trace_id()
        loop = run_agent(
            TracedModel(model, tracer), session, task, spec.output_type, verify,
            allowed_tools=frozenset(t.value for t in spec.tools), budget=budget,
            purpose=f"{spec.use_case}.agent", prompt_version=spec.prompt_version, hold=hold,
        )  # fmt: skip
        with tracer.span("verify.output", as_type="guardrail") as span:
            span.update(output={"passed": loop.output is not None, "problems": loop.problems})
        run = AgentRun(
            use_case=spec.use_case, run_id=run_id, case_id=scope, stop_reason=loop.stop_reason,
            problems=loop.problems, agent_name=spec.name, agent_version=agent_version,
            model=model.name, tool_calls=loop.usage.tool_calls, model_calls=loop.model_calls,
            tokens=loop.usage.tokens, cost_usd=loop.cost_usd, seconds=loop.usage.elapsed_seconds,
            trace_id=trace_id, mode=mode, requested_by=requested_by,
        )  # fmt: skip
        with store.transaction():
            if loop.output is not None:
                item = build(loop.output, run_id)
                run.draft_id = item.approval.subject_id
                store.save_item(tenant, item.kind, run.draft_id, scope, item.body)
                submitted = apply_review_action(
                    item.approval, ReviewAction.SUBMIT, context, store.audit
                )
                store.save_approval(submitted, expected=None)
                run.stop_reason = StopReason.AWAITING_HUMAN
            store.save_run(tenant, scope, run_id, run.model_dump_json())
        root.update(
            output={"stop_reason": run.stop_reason.value, "draft_id": run.draft_id},
            metadata={"tool_calls": run.tool_calls, "cost_usd": round(run.cost_usd, 6)},
        )
        if run.draft_id is None:
            root.update(level="WARNING", status_message=f"no draft: {run.stop_reason.value}")
    scores: dict[str, Any] = {
        "reached_human_review": run.draft_id is not None,
        "output_verified": loop.output is not None,
        "nothing_held": not (loop.output is not None and loop.problems),
        "no_repair_needed": loop.output is not None and not loop.repaired,
        "tools_ok": all(c.status is ToolStatus.OK for c in session.calls),
    }
    for name, passed in scores.items():
        tracer.score(name, int(passed), trace_id=trace_id)
    for name, value in (
        ("run_cost_usd", run.cost_usd), ("run_seconds", run.seconds),
        ("run_tokens_total", run.tokens),
    ):  # fmt: skip
        tracer.score(name, round(value, 6), trace_id=trace_id, data_type="NUMERIC")
    return run


class LiveDrafter:
    """Runs one published Foundry agent for UC5 or UC6. PAID, traced, one run at a time."""

    def __init__(self, spec: AgentSpec, run: Callable[..., AgentRun], tracer: Any = None) -> None:
        from riskguard.agents.foundry import FoundryAgent
        from riskguard.config import get_settings
        from riskguard.observability.tracing import LangfuseTracer

        settings = get_settings()
        self.tracer = tracer or LangfuseTracer.from_settings(settings)
        self._agent, self._run = FoundryAgent.from_settings(settings, spec), run

    def __call__(
        self, scope_id: str, store: Any, requested_by: str | None = None, *, record: bool = False
    ) -> AgentRun:
        from riskguard.usecases.assessment.service import live_session

        with PAID_RUN_LOCK:
            model, version = RecordingModel(self._agent), self._agent.entry.version
            result = self._run(
                model, live_session(scope_id, store, self.tracer), agent_version=version,
                requested_by=requested_by, mode="live",
            )  # fmt: skip
            self.tracer.flush()
        if record and result.draft_id:
            model.save(result.use_case, scope_id, agent=result.agent_name, version=version)
        return result
