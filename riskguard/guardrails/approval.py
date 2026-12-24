"""Approval state machine for every reviewed subject (RG-06, RG-09).

    DRAFT --SUBMIT--> PENDING_REVIEW --APPROVE--> APPROVED
                          |  |  `----REJECT---> REJECTED
                          |  `-------OVERRIDE-> OVERRIDDEN
                          `--RETURN_FOR_REWORK--> DRAFT

Transitions are enforced in code. APPROVE/REJECT/OVERRIDE/RETURN_FOR_REWORK require a human
principal with the matching permission; agents can at most SUBMIT. Reviewer identity comes
from the trusted RequestContext. Segregation of duties: principals who requested or
ran the case (`conflicted_principal_ids`) cannot APPROVE, REJECT or OVERRIDE it.
Every attempt, allowed or denied, is audit logged.
"""

from __future__ import annotations

from uuid import uuid4

from riskguard.guardrails.authorization import (
    Action,
    AuthorizationDecision,
    AuthorizationError,
    RequestContext,
    authorize,
)
from riskguard.observability.audit import AuditLog, AuditOutcome
from riskguard.schemas.review import ApprovalRecord, HumanReview, ReviewAction, ReviewState

TRANSITIONS: dict[tuple[ReviewState, ReviewAction], ReviewState] = {
    (ReviewState.DRAFT, ReviewAction.SUBMIT): ReviewState.PENDING_REVIEW,
    (ReviewState.PENDING_REVIEW, ReviewAction.APPROVE): ReviewState.APPROVED,
    (ReviewState.PENDING_REVIEW, ReviewAction.REJECT): ReviewState.REJECTED,
    (ReviewState.PENDING_REVIEW, ReviewAction.OVERRIDE): ReviewState.OVERRIDDEN,
    (ReviewState.PENDING_REVIEW, ReviewAction.RETURN_FOR_REWORK): ReviewState.DRAFT,
}

ACTION_PERMISSIONS: dict[ReviewAction, Action] = {
    ReviewAction.SUBMIT: Action.SUBMIT_FOR_REVIEW,
    ReviewAction.APPROVE: Action.APPROVE,
    ReviewAction.REJECT: Action.REJECT,
    ReviewAction.OVERRIDE: Action.OVERRIDE,
    ReviewAction.RETURN_FOR_REWORK: Action.RETURN_FOR_REWORK,
}

DECISION_ACTIONS: frozenset[ReviewAction] = frozenset(
    {ReviewAction.APPROVE, ReviewAction.REJECT, ReviewAction.OVERRIDE}
)

HUMAN_ONLY_ACTIONS: frozenset[ReviewAction] = frozenset(
    {
        ReviewAction.APPROVE,
        ReviewAction.REJECT,
        ReviewAction.OVERRIDE,
        ReviewAction.RETURN_FOR_REWORK,
    }
)


class IllegalTransitionError(ValueError):
    pass


class ReviewInputError(ValueError):
    pass


def apply_review_action(
    record: ApprovalRecord,
    action: ReviewAction,
    context: RequestContext,
    audit_log: AuditLog,
    *,
    comment: str | None = None,
    override_outcome: str | None = None,
    conflicted_principal_ids: frozenset[str] = frozenset(),
) -> ApprovalRecord:
    """Return a new record after a permitted transition; raise on any violation."""
    principal = context.principal
    audit_base = {
        "tenant_id": record.tenant_id,
        "case_id": record.case_id,
        "actor_id": principal.principal_id,
        "actor_role": principal.role.value,
        "action": f"review.{action.value.lower()}",
    }

    def deny(reason: str) -> None:
        audit_log.append(
            **audit_base,
            outcome=AuditOutcome.DENIED,
            details={"subject_id": record.subject_id, "reason": reason},
        )

    if context.case_id != record.case_id:
        deny("request case does not match subject case")
        raise AuthorizationError(AuthorizationDecision(False, "case mismatch"))

    decision = authorize(
        principal, ACTION_PERMISSIONS[action], tenant_id=record.tenant_id, case_id=record.case_id
    )
    if not decision.allowed:
        deny(decision.reason)
        raise AuthorizationError(decision)

    if action in HUMAN_ONLY_ACTIONS and not principal.is_human:
        deny("human-only action attempted by non-human principal")
        raise AuthorizationError(AuthorizationDecision(False, "human approval required"))

    if action in DECISION_ACTIONS and principal.principal_id in conflicted_principal_ids:
        deny("segregation of duties: reviewer requested or ran this case")
        raise AuthorizationError(
            AuthorizationDecision(False, "segregation of duties: cannot review own case")
        )

    to_state = TRANSITIONS.get((record.state, action))
    if to_state is None:
        deny(f"illegal transition {record.state} -> {action}")
        raise IllegalTransitionError(f"cannot {action} a subject in state {record.state}")

    if comment is not None and len(comment) > 2000:
        deny("reviewer comment too long")
        raise ReviewInputError("comments are limited to 2000 characters")
    if action in (ReviewAction.REJECT, ReviewAction.OVERRIDE) and not (comment or "").strip():
        deny("missing reviewer comment")
        raise ReviewInputError(f"{action} requires a reviewer comment")
    if action is ReviewAction.OVERRIDE:
        if override_outcome not in record.allowed_outcomes:
            deny("override outcome missing or not allowed")
            raise ReviewInputError("OVERRIDE requires an allowed outcome")
    elif override_outcome is not None:
        deny("override outcome supplied for a non-override action")
        raise ReviewInputError("an override outcome is only valid for OVERRIDE")

    event = audit_log.append(
        **audit_base,
        outcome=AuditOutcome.SUCCEEDED,
        details={
            "subject_id": record.subject_id,
            "from_state": record.state.value,
            "to_state": to_state.value,
            "override_outcome": override_outcome,
        },
    )
    review = HumanReview(
        review_id=f"review-{uuid4().hex}",
        actor_id=principal.principal_id,
        actor_role=principal.role.value,
        action=action,
        from_state=record.state,
        to_state=to_state,
        comment=comment,
        override_outcome=override_outcome,
        audit_event_id=event.event_id,
    )

    final_outcome: str | None = None
    if to_state is ReviewState.APPROVED:
        final_outcome = record.proposed_outcome
    elif to_state is ReviewState.OVERRIDDEN:
        final_outcome = override_outcome

    return ApprovalRecord(
        **record.model_dump(exclude={"state", "final_outcome", "history"}),
        state=to_state,
        final_outcome=final_outcome,
        history=[*record.history, review],
    )
