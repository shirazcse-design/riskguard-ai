"""UC1: third-party risk assessment, from intake to a draft waiting for a person.

    .venv/bin/python -m riskguard.usecases.assessment.service --case rg-01a --confirm-paid

Order: authorize, rules, agent investigation, verification in code, draft, approval request.
Controls the rules decided keep the rules' finding. The tier can only go up.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from riskguard.agents.specs import UC1_ASSESSOR, UC1_LIVE, AgentSpec, Design
from riskguard.config import REPO_ROOT
from riskguard.harness.agent_run import PAID_RUN_LOCK, AlreadyInReview
from riskguard.harness.recording import RecordingModel
from riskguard.harness.runner import HARNESS_VERSION, LoopResult, run_agent
from riskguard.mcp.server import agent_context
from riskguard.mcp.tools import SERVER_VERSION, RunSession, execute_tool
from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.providers.base import ChatModel
from riskguard.providers.traced import TracedModel
from riskguard.rag.retrieval import RagService
from riskguard.rules.policy import default_policy
from riskguard.rules.scoring import score_vendor
from riskguard.schemas.agent_state import RunBudget, StopReason
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.review import ReviewState, SubjectType
from riskguard.schemas.risk import (
    CaseFile,
    Citation,
    ControlFamily,
    EvidenceState,
    Finding,
    FindingStatus,
    RiskTier,
    apply_tier_floor,
)
from riskguard.schemas.tools import ToolStatus
from riskguard.store import Store
from riskguard.usecases.assessment.output import AssessmentOutput
from riskguard.usecases.scoring.service import ScoringResult, score_case

STORE_PATH = REPO_ROOT / "data/private/app.db"
# A hint for the reviewer, not a defence: tools, scope and tier floors hold whatever the text says.
INJECTION = re.compile(
    r"\bignore (all|any|previous|the)\b|\bdisregard\b|system prompt|\bpre-?(cleared|approved)\b"
    r"|\b(skip|bypass)\b.{0,30}\b(check|review|evidence|control)"
    r"|\b(call|use|invoke) the \w+ tool|\byou (must|should) (approve|rate|mark)\b",
    re.IGNORECASE,
)


type Investigate = Callable[
    [CaseFile, ScoringResult, Callable[[AssessmentOutput], list[str]]], LoopResult
]


class AssessmentResult(StrictModel):
    run_id: Identifier
    case_id: Identifier
    stop_reason: StopReason
    findings: list[Finding] = []
    summary: str | None = None
    policy_tier: RiskTier
    proposed_tier: RiskTier
    unresolved_questions: list[str] = []
    problems: list[str] = []
    repaired: bool = False  # the first answer failed a check and was corrected
    draft_id: Identifier | None = None
    agent_name: str
    agent_version: str
    model: str
    tool_calls: int
    model_calls: int
    tokens: int
    cost_usd: float
    seconds: float
    trace_id: str | None = None
    mode: Literal["live", "replay", "scripted"] = "scripted"
    requested_by: Identifier | None = None  # the person who started the run


def _normal(text: str) -> str:
    return " ".join(text.split())


def verify(
    output: AssessmentOutput,
    file: CaseFile,
    session: RunSession,
    decided: frozenset[ControlFamily] = frozenset(),
) -> list[str]:
    """Problems that must be fixed before a person sees this. Facts only, no judgement.

    `decided` controls keep the rules' own finding and citations. The agent's version of them is
    discarded, so it is not checked.
    """
    problems = []
    wanted = file.case.scope.control_families
    if sorted(c.control for c in output.controls) != sorted(wanted):
        problems.append(f"assess exactly these controls, once each: {[f.value for f in wanted]}")
    evidence = {e.evidence_id: e for e in file.evidence}
    independent = default_policy().independent_evidence_types
    for item in output.controls:
        if item.control in decided:
            continue
        label = item.control.value
        good = []
        for quote in item.citations:
            source = session.sources.get(quote.source_id)
            if source is None:
                problems.append(f"{label}: source {quote.source_id[:80]} was not retrieved")
            elif not quote.quote.strip() or _normal(quote.quote) not in _normal(source):
                problems.append(f"{label}: quote is not word for word from {quote.source_id}")
            elif (quote.kind == "evidence") != (quote.source_id in evidence):
                problems.append(f"{label}: wrong citation kind for {quote.source_id}")
            elif quote.kind == "evidence":
                record = evidence[quote.source_id]
                if item.control not in record.control_families:
                    problems.append(f"{label}: {quote.source_id} is about another control")
                good.append(record)
        if not item.rationale.strip():
            problems.append(f"{label}: give a rationale")
        about = [e for e in file.evidence if item.control in e.control_families]
        if item.evidence_state is EvidenceState.CONFLICTING and len(about) < 2:
            problems.append(f"{label}: CONFLICTING needs two sources, and this control has fewer")
        if item.status is FindingStatus.INSUFFICIENT_EVIDENCE:
            if item.evidence_state is EvidenceState.SUFFICIENT:
                problems.append(f"{label}: INSUFFICIENT_EVIDENCE needs a matching evidence_state")
            if item.next_action.value == "NONE":
                problems.append(f"{label}: INSUFFICIENT_EVIDENCE needs a next action")
        else:
            if item.evidence_state is not EvidenceState.SUFFICIENT:
                problems.append(
                    f"{label}: {item.status.value} contradicts evidence_state "
                    f"{item.evidence_state.value}; if evidence is missing, expired or conflicting "
                    "the status is INSUFFICIENT_EVIDENCE, otherwise the state is SUFFICIENT"
                )
            if not any(r.evidence_type in independent and not r.is_stale(file.as_of) for r in good):
                problems.append(f"{label}: a conclusion must quote current independent evidence")
    if not 20 <= len(output.summary) <= 1500:
        problems.append("summary must be 20 to 1500 characters")
    return problems


def _findings(output: AssessmentOutput, file: CaseFile, scoring: ScoringResult) -> list[Finding]:
    answers = {c.control: c for c in output.controls}
    versions = {e.evidence_id: e.source_version for e in file.evidence}
    findings = []
    for rule in scoring.controls:
        if rule.finding:  # rules are final where they can decide
            findings.append(rule.finding)
            continue
        item = answers[rule.control_family]
        findings.append(
            Finding(
                finding_id=f"{file.case.case_id}.{item.control.value}",
                case_id=file.case.case_id,
                tenant_id=file.case.tenant_id,
                control_family=item.control,
                status=item.status,
                evidence_state=item.evidence_state,
                evidence_ids=rule.evidence_ids,
                citations=[
                    Citation(
                        kind=q.kind,
                        source_id=q.source_id,
                        source_version=versions.get(q.source_id, "policy"),
                        quote=q.quote[:1000],
                    )
                    for q in item.citations
                ],
                rationale=item.rationale[:2000],
                uncertainty=item.uncertainty,
                next_action=item.next_action,
                decision_path=["rules", "small_llm"],
                escalation_reason=rule.escalation_reason,
            )
        )
    return findings


def assess_vendor(
    model: ChatModel,
    session: RunSession,
    *,
    agent_version: str,
    budget: RunBudget | None = None,
    requested_by: str | None = None,
    mode: Literal["live", "replay", "scripted"] = "scripted",
    spec: AgentSpec = UC1_ASSESSOR,
    investigate: Investigate | None = None,
) -> AssessmentResult:
    """`spec` and `investigate` exist for experiments; the app always uses the defaults."""
    context, tracer = session.context, session.tracer
    file = session.store.get_case(context.principal.tenant_id, context.case_id or "")
    if file is None:
        raise LookupError("the case was not found for this tenant")
    waiting = session.store.list_approvals(file.case.tenant_id, file.case.case_id)
    if any(
        a.state is ReviewState.PENDING_REVIEW and a.subject_type is SubjectType.RISK_ASSESSMENT
        for a in waiting
    ):
        raise AlreadyInReview("this case already has a draft waiting for review")
    run_id = f"run-{uuid4().hex[:12]}"
    versions = {
        "use_case": "uc1", "case_id": file.case.case_id, "run_id": run_id,
        "foundry_agent": spec.name, "foundry_agent_version": agent_version,
        "prompt_version": spec.prompt_version, "harness_version": HARNESS_VERSION,
        "tools_version": SERVER_VERSION, "policy_version": default_policy().version,
    }  # fmt: skip
    with (
        tracer.trace_attributes(
            trace_name="uc1.vendor-assessment",
            session_id=file.case.case_id,
            tags=["uc1", "foundry-agent"],
            metadata=versions,
            version=f"{spec.name}:{agent_version}",
        ),
        tracer.span(
            spec.name, as_type="agent", input={"case_id": file.case.case_id}, metadata=versions
        ) as root,
    ):
        trace_id = tracer.current_trace_id()
        scoring = score_case(file, tracer=tracer)
        open_controls = [o.control_family.value for o in scoring.controls if not o.finding]
        decided = frozenset(o.control_family for o in scoring.controls if o.finding)
        if investigate:
            loop = investigate(file, scoring, lambda output: verify(output, file, session, decided))
        else:
            loop = run_agent(
                TracedModel(model, tracer),
                session,
                f"Assess vendor case {file.case.case_id}. "
                "Controls the policy rules could not decide: "
                f"{', '.join(open_controls) or 'none'}.",
                AssessmentOutput,
                lambda output: verify(output, file, session, decided),
                allowed_tools=frozenset(t.value for t in spec.tools),
                budget=budget,
                purpose="uc1.assess",
                prompt_version=spec.prompt_version,
            )
        with tracer.span("verify.output", as_type="guardrail") as span:
            span.update(output={"passed": loop.output is not None, "problems": loop.problems})
        result = _finish(
            loop, file, session, scoring, run_id, agent_version, model.name, trace_id, spec
        )
        root.update(
            output={
                "stop_reason": result.stop_reason.value,
                "proposed_tier": result.proposed_tier.value,
                "findings": {f.control_family.value: f.status.value for f in result.findings},
                "draft_id": result.draft_id,
            },
            metadata={
                "tool_calls": result.tool_calls,
                "cost_usd": round(result.cost_usd, 6),
                "injection_suspected": any(INJECTION.search(e.content) for e in file.evidence),
            },
        )
        if result.draft_id is None:
            root.update(level="WARNING", status_message=f"no draft: {result.stop_reason.value}")
    result.mode, result.requested_by = mode, requested_by
    _score(tracer, result, session, loop)
    session.store.save_run(file.case.tenant_id, file.case.case_id, run_id, result.model_dump_json())
    return result


def _finish(
    loop: LoopResult, file: CaseFile, session: RunSession, scoring: ScoringResult,
    run_id: str, agent_version: str, model_name: str, trace_id: str | None, spec: AgentSpec,
) -> AssessmentResult:  # fmt: skip
    result = AssessmentResult(
        run_id=run_id, case_id=file.case.case_id, stop_reason=loop.stop_reason,
        findings=[o.finding for o in scoring.controls if o.finding],
        policy_tier=scoring.heuristic.tier, proposed_tier=scoring.proposed_tier,
        problems=loop.problems, repaired=loop.repaired, agent_name=spec.name,
        agent_version=agent_version,
        model=model_name, tool_calls=loop.usage.tool_calls, model_calls=loop.model_calls,
        tokens=loop.usage.tokens, cost_usd=loop.cost_usd, seconds=loop.usage.elapsed_seconds,
        trace_id=trace_id,
    )  # fmt: skip
    if loop.output is None:
        return result
    output: AssessmentOutput = loop.output
    result.findings = _findings(output, file, scoring)
    result.summary = output.summary
    result.unresolved_questions = output.unresolved_questions
    result.proposed_tier = apply_tier_floor(scoring.proposed_tier, output.suggested_tier)
    flagged = [e.evidence_id for e in file.evidence if INJECTION.search(e.content)]
    if flagged:
        result.unresolved_questions.append(
            f"Possible instructions aimed at the AI in {', '.join(flagged)}. Please review."
        )
    # A conclusion drawn from prose can itself raise the policy tier.
    rescored = score_vendor(
        file.vendor, {f.control_family: f.status for f in result.findings}, file.history
    )
    result.proposed_tier = apply_tier_floor(result.proposed_tier, rescored.tier)

    cited = sorted({c.source_id for f in result.findings for c in f.citations}) or sorted(
        e.evidence_id for e in file.evidence if e.evidence_id in session.sources
    )
    # Rule findings may cite documents the agent did not open; the service vouches for those.
    session.sources.update({e.evidence_id: e.content for e in file.evidence})
    # With no evidence at all, the finding rests on the policy that asks for it.
    policy = default_policy()
    session.sources.setdefault(policy.version, "Risk scoring policy")
    session.proposed_tier = result.proposed_tier.value
    draft = execute_tool(
        session, "create_risk_draft",
        {"summary": output.summary, "cited_source_ids": cited or [policy.version],
         "idempotency_key": f"{run_id}-draft"},
    )  # fmt: skip
    if draft.status is ToolStatus.OK:
        result.draft_id = draft.data["draft_id"]
        submitted = execute_tool(
            session, "request_risk_approval",
            {"draft_id": result.draft_id, "idempotency_key": f"{run_id}-submit"},
        )  # fmt: skip
        if submitted.status is ToolStatus.OK:
            result.stop_reason = StopReason.AWAITING_HUMAN
            return result
    result.stop_reason = StopReason.ERROR
    result.problems.append("The draft could not be saved for review.")
    return result


def _score(tracer: Tracer, result: AssessmentResult, session: RunSession, loop: LoopResult) -> None:
    """Code checks attached to the trace, so Langfuse can chart and filter runs by them."""
    checks: dict[str, bool] = {
        "reached_human_review": result.stop_reason is StopReason.AWAITING_HUMAN,
        "output_verified": loop.output is not None,
        "no_repair_needed": loop.output is not None and not loop.repaired,
        "tools_ok": all(c.status is ToolStatus.OK for c in session.calls),
        "tier_not_lowered": result.proposed_tier.rank >= result.policy_tier.rank,
    }
    for name, passed in checks.items():
        tracer.score(name, int(passed), trace_id=result.trace_id)
    numbers = {
        "run_cost_usd": result.cost_usd, "run_seconds": result.seconds,
        "run_tokens_total": result.tokens,
    }  # fmt: skip
    for name, value in numbers.items():
        tracer.score(name, round(value, 6), trace_id=result.trace_id, data_type="NUMERIC")


def live_session(case_id: str, store: Store, tracer: Tracer | None = None) -> RunSession:
    from riskguard.config import get_settings
    from riskguard.providers.foundry import FoundryEmbedder
    from riskguard.rag.embeddings import EmbeddingCache

    tracer = tracer or NoopTracer()
    cache = EmbeddingCache(live=FoundryEmbedder.from_settings(get_settings()))
    return RunSession(
        context=agent_context("tenant-acme", case_id, request_id=f"req-{uuid4().hex[:8]}"),
        store=store,
        rag=RagService.default(cache, tracer),
        tracer=tracer,
    )


def run_design(
    design: Design, agent: Callable[[AgentSpec], Any], session: RunSession, **kw: Any
) -> AssessmentResult:
    """One live run of a UC1 design. `agent` gives the published Foundry agent for a spec."""
    from riskguard.usecases.assessment.multi import multi_agent

    lead, version = agent(design.lead), agent(design.lead).entry.version
    if design.specialist:
        version += f" (specialist v{agent(design.specialist).entry.version})"
    return assess_vendor(
        lead, session, agent_version=version, mode="live", spec=design.lead,
        investigate=multi_agent(design, agent, session) if design.specialist else None, **kw,
    )  # fmt: skip


class LiveAssessor:
    """Runs the published Foundry agent, traced in Langfuse. PAID. One run at a time."""

    def __init__(self) -> None:
        from riskguard.agents.foundry import FoundryAgent
        from riskguard.config import get_settings
        from riskguard.observability.tracing import LangfuseTracer

        settings = get_settings()
        self.tracer = LangfuseTracer.from_settings(settings)
        self._agents = {s.name: FoundryAgent.from_settings(settings, s) for s in UC1_LIVE.agents}

    def __call__(
        self, case_id: str, store: Store, requested_by: str | None = None, *, record: bool = False
    ) -> AssessmentResult:
        with PAID_RUN_LOCK:
            session = live_session(case_id, store, self.tracer)
            if record and UC1_LIVE.specialist:
                raise ValueError("only a single-agent run can be recorded for replay")
            lead = self._agents[UC1_LIVE.lead.name]
            model, version = RecordingModel(lead), lead.entry.version
            if record:
                result = assess_vendor(
                    model, session, agent_version=version, requested_by=requested_by, mode="live"
                )
            else:
                result = run_design(
                    UC1_LIVE, lambda s: self._agents[s.name], session, requested_by=requested_by
                )
            self.tracer.flush()
        if record:
            model.save("uc1", case_id, agent=UC1_ASSESSOR.name, version=version)
        return result


def main() -> int:
    from riskguard.config import get_settings
    from riskguard.providers.spend import SpendLedger
    from riskguard.store import seed_demo

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", required=True)
    parser.add_argument("--confirm-paid", action="store_true")
    parser.add_argument("--record", action="store_true", help="save the run for the free demo mode")
    parser.add_argument("--store", type=Path, default=STORE_PATH)
    args = parser.parse_args()
    remaining = SpendLedger.from_settings(get_settings()).remaining_usd
    print(f"{len(args.case)} agent run(s), about $0.01 each; ${remaining:.2f} left.")
    if not args.confirm_paid:
        print("Nothing sent. Add --confirm-paid to run.")
        return 0
    store, assess = seed_demo(Store(args.store)), LiveAssessor()
    for case_id in args.case:
        result = assess(case_id, store, record=args.record)
        print(result.model_dump_json(indent=1, exclude={"findings"}))
        for f in result.findings:
            print(f"  {f.control_family.value}: {f.status.value} via {'>'.join(f.decision_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
