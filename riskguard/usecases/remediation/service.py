"""UC5: remediation plans for confirmed gaps, and closure checks on finished work.

The agent proposes treatments, owners and steps. Code sets every date from the Remediation
Standard, checks the plan and sends it to a risk owner. Nothing here carries out a plan.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from riskguard.agents.specs import UC5_PLANNER
from riskguard.datagen.cases import _document
from riskguard.guardrails.approval import ReviewInputError
from riskguard.guardrails.authorization import Action, RequestContext, require
from riskguard.harness.agent_run import (
    AgentRun,
    Mode,
    ReviewItem,
    refuse_if_waiting,
    run_for_review,
)
from riskguard.mcp.tools import RunSession
from riskguard.ml import remediation_model
from riskguard.observability.audit import AuditOutcome
from riskguard.providers.base import ChatModel
from riskguard.rules.treatment import treatment_policy
from riskguard.schemas.common import Identifier, StrictModel, utcnow
from riskguard.schemas.review import ApprovalRecord, ReviewState, SubjectType
from riskguard.schemas.risk import CaseFile, ControlFamily, EvidenceRecord, EvidenceType, RiskTier
from riskguard.store import Store
from riskguard.usecases.acceptance.requests import RiskAcceptance, acceptance_status
from riskguard.usecases.monitoring.service import ClosureCheck, ClosureOutcome, verify_closure
from riskguard.usecases.remediation.output import PlanOutput, Treatment
from riskguard.usecases.tiers import decided_assessment

KIND = SubjectType.REMEDIATION_PLAN.value


class Milestone(StrictModel):
    title: str
    kind: str
    due: date


class PlanItem(StrictModel):
    control: ControlFamily
    treatment: Treatment
    action: str
    owner_id: Identifier
    owner_title: str
    milestones: list[Milestone]
    estimated_days: int  # from the UC2 model: a planning estimate, not a commitment
    interim_control: str
    closure_evidence: str
    citations: list[dict[str, str]]


class RemediationPlan(StrictModel):
    subject_id: Identifier
    case_id: Identifier
    tier: RiskTier
    assessment_id: Identifier
    approved_on: date
    deadline: date
    overdue: bool  # the policy deadline had passed when the plan was drafted
    summary: str
    items: list[PlanItem]
    evidence_requests: list[ControlFamily]  # unresolved controls: get evidence, do not "fix"
    unresolved_questions: list[str]
    requested_by: Identifier | None
    trace_id: str | None = None


class Closure(StrictModel):
    closure_id: Identifier
    case_id: Identifier
    control: ControlFamily
    checked_on: date
    verified_by: Identifier
    check: ClosureCheck


def estimate_days(file: CaseFile, control: ControlFamily) -> int:
    _, model, _ = remediation_model.trained()
    row = remediation_model.features(
        family=control, category=file.vendor.category, criticality=file.vendor.criticality,
        open_findings=file.history.open_findings,
    )  # fmt: skip
    return max(1, round(float(model.predict([row])[0])))


def active_acceptances(
    store: Store, tenant_id: str, case_id: str, today: date
) -> set[ControlFamily]:
    items = [
        RiskAcceptance.model_validate_json(b)
        for b in store.list_items(tenant_id, "risk_acceptance", case_id)
    ]
    return {
        i.form.control
        for i in items
        if acceptance_status(i, store.get_approval(tenant_id, i.subject_id), today) == "ACTIVE"
    }


def closed_controls(store: Store, tenant_id: str, case_id: str) -> set[ControlFamily]:
    """Controls whose latest check closed the finding."""
    latest: dict[ControlFamily, ClosureOutcome] = {}
    for body in store.list_items(tenant_id, "closure", case_id):
        closure = Closure.model_validate_json(body)
        latest[closure.control] = closure.check.outcome
    return {c for c, outcome in latest.items() if outcome is ClosureOutcome.CLOSED}


def _same(quote: str, source: str) -> bool:
    return bool(quote.strip()) and " ".join(quote.split()) in " ".join(source.split())


def verify_plan(
    output: PlanOutput, file: CaseFile, session: RunSession, gaps: list[ControlFamily],
    deadline_days: int, accepted: set[ControlFamily],
) -> list[str]:  # fmt: skip
    """Facts a plan must satisfy before a person sees it (Remediation Standard, 1 to 3)."""
    problems = []
    if sorted(i.control for i in output.items) != sorted(gaps):
        problems.append(f"plan exactly these controls, once each: {[g.value for g in gaps]}")
    owners = {o.owner_id: o for o in treatment_policy().owners}
    evidence = {e.evidence_id: e for e in file.evidence}
    for item in output.items:
        label = item.control.value
        owner = owners.get(item.owner_id)
        if owner is None or item.control not in owner.controls:
            problems.append(f"{label}: owner_id must be a listed owner of this control")
        if item.treatment is Treatment.ACCEPT and item.control not in accepted:
            problems.append(f"{label}: ACCEPT needs an active risk acceptance")
        shares = [m.percent_of_time for m in item.milestones]
        if not 2 <= len(shares) <= 5 or shares != sorted(set(shares)) or shares[0] < 1:
            problems.append(f"{label}: give 2 to 5 milestones with rising percent_of_time")
        elif shares[-1] != 100 or item.milestones[-1].kind != "verification":
            problems.append(f"{label}: the last milestone must be a verification at 100 percent")
        if any(not m.title.strip() for m in item.milestones):
            problems.append(f"{label}: every milestone needs a title")
        if len(item.action.strip()) < 15 or len(item.closure_evidence.strip()) < 10:
            problems.append(f"{label}: action and closure_evidence must be specific")
        if estimate_days(file, item.control) > deadline_days and not item.interim_control.strip():
            problems.append(f"{label}: the work outlasts the deadline, so add an interim_control")
        shows_gap = False
        for quote in item.citations:
            source = session.sources.get(quote.source_id)
            if source is None:
                problems.append(f"{label}: source {quote.source_id[:80]} was not retrieved")
            elif not _same(quote.quote, source):
                problems.append(f"{label}: quote is not word for word from {quote.source_id}")
            elif quote.source_id in evidence:
                shows_gap |= item.control in evidence[quote.source_id].control_families
        if not shows_gap:
            problems.append(f"{label}: quote evidence about this control")
    if not 20 <= len(output.summary) <= 1000:
        problems.append("summary must be 20 to 1000 characters")
    return problems


def plan_remediation(
    model: ChatModel, session: RunSession, *, agent_version: str,
    requested_by: str | None = None, mode: Mode = "scripted",
) -> AgentRun:  # fmt: skip
    store, tenant = session.store, session.context.principal.tenant_id
    file = store.get_case(tenant, session.context.case_id or "")
    if file is None:
        raise LookupError("the case was not found for this tenant")
    case_id = file.case.case_id
    decided = decided_assessment(store, tenant, case_id)
    if decided is None:
        raise ReviewInputError("the assessment must be approved before planning remediation")
    refuse_if_waiting(session, KIND)
    assessment, record = decided
    closed = closed_controls(store, tenant, case_id)
    by_status: dict[str, list[ControlFamily]] = {}
    for f in assessment["findings"]:
        by_status.setdefault(f["status"], []).append(ControlFamily(f["control_family"]))
    gaps = [g for g in by_status.get("CONTROL_GAP", []) if g not in closed]
    if not gaps:
        raise ReviewInputError("this case has no open control gap to plan for")

    policy, tier = treatment_policy(), RiskTier(record.final_outcome)
    today, days = utcnow().date(), policy.remediation_days[tier]
    approved_on = record.history[-1].created_at.date()
    deadline = approved_on + timedelta(days=days)
    accepted = active_acceptances(store, tenant, case_id, today)
    owners = [
        f"{o.owner_id} ({o.title}): {', '.join(c.value for c in o.controls)}"
        for o in policy.owners
        if set(o.controls) & set(gaps)
    ]
    task = (
        f"Plan remediation for vendor case {case_id}, approved as {tier.value}.\n"
        f"Confirmed gaps: {', '.join(g.value for g in gaps)}.\n"
        f"Deadline: {days} days.\n"
        f"Active risk acceptances: {', '.join(sorted(accepted)) or 'none'}.\n"
        "Owners:\n- " + "\n- ".join(owners)
    )

    def build(output: PlanOutput, run_id: str) -> ReviewItem:
        titles = {o.owner_id: o.title for o in policy.owners}
        span = max(1, (deadline - today).days)
        plan = RemediationPlan(
            subject_id=f"plan-{run_id.removeprefix('run-')}",
            case_id=case_id, tier=tier, assessment_id=record.subject_id, approved_on=approved_on,
            deadline=deadline, overdue=deadline <= today, summary=output.summary,
            items=[
                PlanItem(
                    control=i.control, treatment=i.treatment, action=i.action,
                    owner_id=i.owner_id, owner_title=titles[i.owner_id],
                    milestones=[
                        Milestone(
                            title=m.title, kind=m.kind,
                            due=today + timedelta(days=max(1, span * m.percent_of_time // 100)),
                        )
                        for m in i.milestones
                    ],
                    estimated_days=estimate_days(file, i.control),
                    interim_control=i.interim_control, closure_evidence=i.closure_evidence,
                    citations=[{"source_id": c.source_id, "quote": c.quote} for c in i.citations],
                )
                for i in output.items
            ],
            evidence_requests=by_status.get("INSUFFICIENT_EVIDENCE", []),
            unresolved_questions=output.unresolved_questions, requested_by=requested_by,
            trace_id=session.tracer.current_trace_id(),
        )  # fmt: skip
        return ReviewItem(
            kind=KIND, body=plan.model_dump_json(),
            approval=ApprovalRecord(
                subject_id=plan.subject_id, subject_type=SubjectType.REMEDIATION_PLAN,
                case_id=case_id, tenant_id=tenant, allowed_outcomes=["PLANNED"],
                proposed_outcome="PLANNED",
            ),
        )  # fmt: skip

    return run_for_review(
        model, session, UC5_PLANNER, task,
        lambda output: verify_plan(output, file, session, gaps, days, accepted), build,
        agent_version=agent_version, requested_by=requested_by, mode=mode,
    )  # fmt: skip


SAMPLES = {
    "audit_pass": "New audit report: the control works",  # nosec B105
    "audit_fail": "New audit report: the control still fails",
    "vendor_statement": "Statement from the vendor that work is finished",
}


def sample_evidence(file: CaseFile, control: ControlFamily, sample: str) -> EvidenceRecord:
    """Synthetic closure evidence for the demo, dated now."""
    kind = EvidenceType.QUESTIONNAIRE if sample == "vendor_statement" else EvidenceType.AUDIT_REPORT
    base: Any = _document(
        file.case.case_id, file.vendor, control, kind,
        "bad" if sample == "audit_fail" else "good",
    )  # fmt: skip
    now = utcnow()
    return base.model_copy(
        update={
            "evidence_id": f"{file.case.case_id}-{control.value[:3]}-{sample.replace('_', '-')}",
            "observed_at": now, "valid_until": now + timedelta(days=365),
        }
    )  # fmt: skip


def check_closure(
    store: Store, context: RequestContext, control: ControlFamily, evidence: EvidenceRecord,
    checked_at: datetime,
) -> Closure:  # fmt: skip
    """Record whether new evidence closes a gap in an approved plan (RG-10)."""
    principal, case_id = context.principal, context.case_id or ""
    tenant = principal.tenant_id
    require(principal, Action.VERIFY_CLOSURE, tenant_id=tenant, case_id=case_id)
    file = store.get_case(tenant, case_id)
    approved = [
        plan
        for plan in map(
            RemediationPlan.model_validate_json, store.list_items(tenant, KIND, case_id)
        )
        if (a := store.get_approval(tenant, plan.subject_id)) and a.state is ReviewState.APPROVED
    ]
    item = next((i for p in approved[::-1] for i in p.items if i.control is control), None)
    if file is None or item is None:
        raise ReviewInputError("there is no approved plan for this control")
    check = verify_closure(
        file, control, evidence, found_on=file.as_of, checked_at=checked_at,
        owner_id=item.owner_id, verifier_id=principal.principal_id,
    )  # fmt: skip
    count = len(store.list_items(tenant, "closure", case_id))
    closure = Closure(
        closure_id=f"{case_id}.closure-{count + 1}", case_id=case_id, control=control,
        checked_on=checked_at.date(), verified_by=principal.principal_id, check=check,
    )  # fmt: skip
    with store.transaction():
        store.save_item(tenant, "closure", closure.closure_id, case_id, closure.model_dump_json())
        store.audit.append(
            tenant_id=tenant, case_id=case_id, actor_id=principal.principal_id,
            actor_role=principal.role.value, action="remediation.verify_closure",
            outcome=AuditOutcome.SUCCEEDED,
            details={"control": control.value, "result": check.outcome.value},
        )  # fmt: skip
    return closure
