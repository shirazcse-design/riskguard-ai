"""Human decisions on drafts (RG-06, RG-09), shared by every use case.

Adds two rules to the approval state machine: authority depends on the tier (Third-Party Risk
Management Standard, section 7), and nobody decides a case they requested or ran.
"""

from __future__ import annotations

import json
from typing import Any

from riskguard.guardrails.approval import (
    DECISION_ACTIONS,
    IllegalTransitionError,
    ReviewInputError,
    apply_review_action,
)
from riskguard.guardrails.authorization import (
    AuthorizationDecision,
    AuthorizationError,
    RequestContext,
    Role,
)
from riskguard.observability.audit import AuditOutcome
from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.schemas.review import ApprovalRecord, ReviewAction, ReviewState, SubjectType
from riskguard.schemas.risk import RiskTier
from riskguard.store import Store


def subject_body(store: Store, record: ApprovalRecord) -> dict[str, Any]:
    """The stored record under review. UC1 drafts have none: their run holds the detail."""
    body = store.get_item(record.tenant_id, record.subject_type.value, record.subject_id)
    return json.loads(body) if body else {}


def deciding_role(
    record: ApprovalRecord,
    override_outcome: str | None = None,
    *,
    subject_tier: str | None = None,
) -> Role:
    """The higher of the proposed and chosen tier sets the authority.

    So lowering a High case to Low still needs the GRC leader. An acceptance carries the tier of
    the risk it accepts. Plans and questionnaire answers belong to the risk owner.
    """
    if record.subject_type in (SubjectType.REMEDIATION_PLAN, SubjectType.QUESTIONNAIRE_RESPONSE):
        return Role.RISK_OWNER
    if record.subject_type is SubjectType.RISK_ACCEPTANCE:
        if subject_tier is None:
            return Role.GRC_LEADER  # the stricter choice when the tier is unknown
        return Role.GRC_LEADER if RiskTier(subject_tier).rank >= 2 else Role.RISK_OWNER
    tiers = [RiskTier(record.proposed_outcome)]
    if override_outcome in set(RiskTier):
        tiers.append(RiskTier(override_outcome))
    top = max(tiers, key=lambda t: t.rank)
    return Role.GRC_LEADER if top.rank >= RiskTier.HIGH.rank else Role.RISK_OWNER


def _run_for(store: Store, record: ApprovalRecord) -> dict | None:
    runs = (json.loads(b) for b in store.list_runs(record.tenant_id, record.case_id))
    return next((r for r in runs if r["draft_id"] == record.subject_id), None)


def decide(
    store: Store,
    context: RequestContext,
    subject_id: str,
    action: ReviewAction,
    *,
    comment: str | None = None,
    override_outcome: str | None = None,
    tracer: Tracer | None = None,
) -> ApprovalRecord:
    """Apply one reviewer action. The decision and its audit event are saved together."""
    tenant = context.principal.tenant_id
    failure: Exception | None = None
    with store.transaction():  # a refusal commits its audit event before it is raised
        record = store.get_approval(tenant, subject_id)
        if record is None:
            raise LookupError("the draft was not found")
        file = store.get_case(tenant, record.case_id)
        run = _run_for(store, record)
        conflicted = {file.case.requested_by} if file else set()
        if run and run.get("requested_by"):
            conflicted.add(run["requested_by"])
        subject = subject_body(store, record)
        if subject.get("requested_by"):
            conflicted.add(subject["requested_by"])
        needed = deciding_role(record, override_outcome, subject_tier=subject.get("tier"))
        role = context.principal.role
        if (
            action in DECISION_ACTIONS
            and role is Role.RISK_OWNER
            and needed is Role.GRC_LEADER
            and context.case_id == record.case_id
        ):
            reason = "High and Critical risks are decided by the GRC leader"
            store.audit.append(
                tenant_id=tenant,
                case_id=record.case_id,
                actor_id=context.principal.principal_id,
                actor_role=role.value,
                action=f"review.{action.value.lower()}",
                outcome=AuditOutcome.DENIED,
                details={"subject_id": subject_id, "reason": reason},
            )
            failure = AuthorizationError(AuthorizationDecision(False, reason))
        else:
            try:
                updated = apply_review_action(
                    record,
                    action,
                    context,
                    store.audit,
                    comment=comment,
                    override_outcome=override_outcome,
                    conflicted_principal_ids=frozenset(conflicted),
                )
                store.save_approval(updated, expected=record)
            except (AuthorizationError, IllegalTransitionError, ReviewInputError) as exc:
                failure = exc
    if failure:
        raise failure

    if run and run.get("trace_id"):  # links human feedback to the agent run in Langfuse
        tracer = tracer or NoopTracer()
        trace = run["trace_id"]
        tracer.score("human_decision", action.value, trace_id=trace, data_type="CATEGORICAL")
        if updated.state is not ReviewState.DRAFT:
            agreed = updated.state is ReviewState.APPROVED
            tracer.score("human_agreed", int(agreed), trace_id=trace)
        tracer.flush()
    return updated
