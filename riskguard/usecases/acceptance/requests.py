"""UC7: ask to accept a risk for a limited time (Risk Acceptance Standard).

Code sets the longest period, sends the request to the right person and ends every acceptance on
its date. No agent takes part: PRD §5 rules out autonomous risk acceptance.
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

from pydantic import Field

from riskguard.guardrails.approval import ReviewInputError, apply_review_action
from riskguard.guardrails.authorization import Action, RequestContext, require
from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.rules.treatment import treatment_policy
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.review import ApprovalRecord, ReviewAction, ReviewState, SubjectType
from riskguard.schemas.risk import ControlFamily, RiskTier
from riskguard.store import Store
from riskguard.usecases.tiers import decided_assessment


class AcceptanceForm(StrictModel):
    """Section 4: requests missing any of these are returned."""

    control: ControlFamily
    risk: str = Field(min_length=10, max_length=1000)
    reason: str = Field(min_length=10, max_length=1000)
    compensating_controls: str = Field(min_length=10, max_length=1000)
    business_owner: str = Field(min_length=3, max_length=200)
    end_date: date


class RiskAcceptance(StrictModel):
    subject_id: Identifier
    case_id: Identifier
    form: AcceptanceForm
    tier: RiskTier
    requested_by: Identifier
    requested_on: date
    trace_id: str | None = None


def request_acceptance(
    store: Store,
    context: RequestContext,
    form: AcceptanceForm,
    today: date,
    tracer: Tracer | None = None,
) -> RiskAcceptance:
    principal, case_id = context.principal, context.case_id or ""
    tenant = principal.tenant_id
    require(principal, Action.REQUEST_ACCEPTANCE, tenant_id=tenant, case_id=case_id)
    decided = decided_assessment(store, tenant, case_id)
    if decided is None:
        raise ReviewInputError("the assessment must be approved before its risks can be accepted")
    run, record = decided
    gaps = {f["control_family"] for f in run["findings"] if f["status"] == "CONTROL_GAP"}
    if form.control.value not in gaps:
        raise ReviewInputError("only a confirmed control gap can be accepted")
    tier = RiskTier(record.final_outcome)
    longest = today + timedelta(days=treatment_policy().acceptance_max_days[tier])
    if not today < form.end_date <= longest:
        raise ReviewInputError(
            f"a {tier.value.capitalize()} risk can be accepted until {longest} at the latest"
        )
    for body in store.list_items(tenant, "risk_acceptance", case_id):
        other = RiskAcceptance.model_validate_json(body)
        if other.form.control is form.control and acceptance_status(
            other, store.get_approval(tenant, other.subject_id), today
        ) in ("WAITING", "ACTIVE"):
            raise ReviewInputError("this risk already has an open acceptance")
    item = RiskAcceptance(
        subject_id=f"accept-{uuid4().hex[:10]}", case_id=case_id, form=form, tier=tier,
        requested_by=principal.principal_id, requested_on=today,
    )  # fmt: skip
    draft = ApprovalRecord(
        subject_id=item.subject_id, subject_type=SubjectType.RISK_ACCEPTANCE, case_id=case_id,
        tenant_id=tenant, allowed_outcomes=["ACCEPTED"], proposed_outcome="ACCEPTED",
    )  # fmt: skip
    tracer = tracer or NoopTracer()
    with (
        tracer.trace_attributes(trace_name="uc7.risk-acceptance", session_id=case_id, tags=["uc7"]),
        tracer.span("uc7-risk-acceptance", input={"case_id": case_id}) as span,
        store.transaction(),
    ):
        item.trace_id = tracer.current_trace_id()
        store.save_item(tenant, "risk_acceptance", item.subject_id, case_id, item.model_dump_json())
        submitted = apply_review_action(draft, ReviewAction.SUBMIT, context, store.audit)
        store.save_approval(submitted, expected=None)
        span.update(output={"subject_id": item.subject_id, "tier": tier.value})
    return item


def acceptance_status(item: RiskAcceptance, record: ApprovalRecord | None, today: date) -> str:
    """Worked out on every read, so an acceptance cannot outlive its end date."""
    if record is None or record.state in (ReviewState.DRAFT, ReviewState.REJECTED):
        return "NOT_ACCEPTED"
    if record.state is ReviewState.PENDING_REVIEW:
        return "WAITING"
    return "ACTIVE" if today <= item.form.end_date else "EXPIRED"
