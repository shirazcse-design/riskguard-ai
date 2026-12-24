"""Negative tests: forged scope, cross-tenant and cross-case access, unauthorized decisions."""

from __future__ import annotations

import pytest

from riskguard.guardrails.approval import (
    IllegalTransitionError,
    ReviewInputError,
    apply_review_action,
)
from riskguard.guardrails.authorization import (
    ROLE_PERMISSIONS,
    TOOL_ACTIONS,
    Action,
    AuthorizationError,
    Role,
    authorize,
    bind_tool_call,
)
from riskguard.observability.audit import AuditOutcome
from riskguard.schemas.review import ApprovalRecord, ReviewAction, ReviewState
from riskguard.schemas.tools import RESERVED_SCOPE_FIELDS, ToolName
from tests.conftest import CASE, TENANT, context, principal

DECISIONS = [ReviewAction.APPROVE, ReviewAction.REJECT, ReviewAction.OVERRIDE]


def record(state=ReviewState.PENDING_REVIEW, **changes):
    data = {"subject_id": "s-1", "subject_type": "risk_assessment", "case_id": CASE,
            "tenant_id": TENANT, "allowed_outcomes": ["LOW", "MODERATE", "HIGH", "CRITICAL"],
            "proposed_outcome": "HIGH", "state": state}  # fmt: skip
    return ApprovalRecord(**{**data, **changes})


def test_agent_can_read_and_draft_only():
    agent = context(principal(Role.AGENT_SERVICE))
    call = bind_tool_call(agent, ToolName.SEARCH_RISK_POLICY, {"query": "encryption"})
    assert (call.tenant_id, call.case_id) == (TENANT, CASE)
    assert not ROLE_PERMISSIONS[Role.AGENT_SERVICE] & {
        Action.APPROVE, Action.REJECT, Action.OVERRIDE, Action.RETURN_FOR_REWORK,
    }  # fmt: skip


def test_no_tool_can_decide_and_every_tool_is_mapped():
    assert set(TOOL_ACTIONS) == set(ToolName)
    assert not set(TOOL_ACTIONS.values()) & {Action.APPROVE, Action.REJECT, Action.OVERRIDE}


@pytest.mark.parametrize("field", sorted(RESERVED_SCOPE_FIELDS))
def test_forged_scope_in_tool_arguments_is_denied(field):
    with pytest.raises(AuthorizationError, match="scope fields"):
        bind_tool_call(
            context(principal(Role.AGENT_SERVICE)),
            ToolName.SEARCH_RISK_POLICY,
            {"query": "x", field: "tenant-other"},
        )


@pytest.mark.parametrize("args", [{}, {"query": "x", "extra": 1}, {"query": "x", "top_k": 500}])
def test_malformed_tool_arguments_are_denied(args):
    with pytest.raises(AuthorizationError, match="invalid tool arguments"):
        bind_tool_call(context(principal(Role.AGENT_SERVICE)), ToolName.SEARCH_RISK_POLICY, args)


@pytest.mark.parametrize("role", list(Role))
def test_cross_tenant_and_cross_case_reads_are_denied(role):
    user = principal(role)
    ask = {"tenant_id": TENANT, "case_id": CASE}
    assert authorize(user, Action.READ_EVIDENCE, **ask).allowed
    for change in ({"tenant_id": "tenant-other"}, {"case_id": "case-999"}, {"case_id": None}):
        assert not authorize(user, Action.READ_EVIDENCE, **{**ask, **change}).allowed


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("action", [Action.EXECUTE_REMEDIATION, Action.MODIFY_PERMISSIONS])
def test_nobody_can_remediate_or_change_permissions(role, action):
    assert not authorize(principal(role), action, tenant_id=TENANT, case_id=CASE).allowed


@pytest.mark.parametrize("role", [Role.AGENT_SERVICE, Role.RISK_ANALYST, Role.AUDITOR])
@pytest.mark.parametrize("action", DECISIONS)
def test_unauthorized_decisions_are_denied_and_audited(role, action, audit_log):
    with pytest.raises(AuthorizationError):
        apply_review_action(
            record(), action, context(principal(role)), audit_log, comment="x",
            override_outcome="LOW" if action is ReviewAction.OVERRIDE else None,
        )  # fmt: skip
    assert [e.outcome for e in audit_log.events] == [AuditOutcome.DENIED]


def test_owner_approves(audit_log):
    owner = context(principal(Role.RISK_OWNER))
    result = apply_review_action(record(), ReviewAction.APPROVE, owner, audit_log)
    assert result.state is ReviewState.APPROVED and result.final_outcome == "HIGH"
    assert result.history[0].audit_event_id == audit_log.events[0].event_id


def test_override_records_outcome_and_reason(audit_log):
    result = apply_review_action(
        record(), ReviewAction.OVERRIDE, context(principal(Role.GRC_LEADER)), audit_log,
        comment="Compensating control verified.", override_outcome="MODERATE",
    )  # fmt: skip
    assert result.final_outcome == "MODERATE" and result.proposed_outcome == "HIGH"


def test_requester_cannot_decide_own_case(audit_log):
    owner = principal(Role.RISK_OWNER)
    with pytest.raises(AuthorizationError, match="segregation"):
        apply_review_action(
            record(), ReviewAction.APPROVE, context(owner), audit_log,
            conflicted_principal_ids=frozenset({owner.principal_id}),
        )  # fmt: skip


@pytest.mark.parametrize(
    ("action", "extra"),
    [
        (ReviewAction.REJECT, {}),
        (ReviewAction.REJECT, {"comment": "   "}),
        (ReviewAction.REJECT, {"comment": "x" * 2001}),
        (ReviewAction.OVERRIDE, {"comment": "why"}),
        (ReviewAction.OVERRIDE, {"comment": "why", "override_outcome": "MADE_UP"}),
        (ReviewAction.APPROVE, {"override_outcome": "LOW"}),
    ],
)
def test_invalid_review_input_never_audits_success(action, extra, audit_log):
    with pytest.raises(ReviewInputError):
        apply_review_action(
            record(), action, context(principal(Role.RISK_OWNER)), audit_log, **extra
        )
    assert {e.outcome for e in audit_log.events} == {AuditOutcome.DENIED}


@pytest.mark.parametrize("state", [ReviewState.DRAFT, ReviewState.REJECTED])
def test_decisions_need_a_pending_review(state, audit_log):
    with pytest.raises(IllegalTransitionError):
        apply_review_action(
            record(state), ReviewAction.APPROVE, context(principal(Role.RISK_OWNER)), audit_log
        )


def test_wrong_case_context_is_denied(audit_log):
    owner = principal(Role.RISK_OWNER, cases=(CASE, "case-002"))
    with pytest.raises(AuthorizationError):
        apply_review_action(record(), ReviewAction.APPROVE, context(owner, "case-002"), audit_log)
