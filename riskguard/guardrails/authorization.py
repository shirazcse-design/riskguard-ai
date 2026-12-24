"""Deterministic, deny-by-default authorization (PRD §10, §12, §18).

Identity, role, tenant and authorized cases originate only from a `RequestContext` built by
the trusted application/auth layer. Model output can never widen scope: tool arguments that
contain scope fields are rejected, and every check runs in code independently of the model.

Check order: known role → tenant match → case membership → role permission.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import ValidationError

from riskguard.schemas.tools import (
    RESERVED_SCOPE_FIELDS,
    TOOL_ARGS,
    ToolCallArgs,
    ToolName,
)


class Role(StrEnum):
    RISK_ANALYST = "risk_analyst"
    RISK_OWNER = "risk_owner"
    GRC_LEADER = "grc_leader"
    AUDITOR = "auditor"
    AGENT_SERVICE = "agent_service"


class Action(StrEnum):
    CREATE_CASE = "create_case"
    RUN_AGENT = "run_agent"
    READ_REGISTER = "read_register"
    READ_POLICY = "read_policy"
    READ_VENDOR = "read_vendor"
    READ_EVIDENCE = "read_evidence"
    READ_AUDIT_LOG = "read_audit_log"
    CALCULATE_SCORE = "calculate_score"
    CREATE_DRAFT = "create_draft"
    SUBMIT_FOR_REVIEW = "submit_for_review"
    APPROVE = "approve"
    REJECT = "reject"
    OVERRIDE = "override"
    RETURN_FOR_REWORK = "return_for_rework"
    REQUEST_ACCEPTANCE = "request_acceptance"
    VERIFY_CLOSURE = "verify_closure"
    RUN_MONITORING = "run_monitoring"
    # Granted to no role, so always denied (PRD §5: no autonomous remediation).
    EXECUTE_REMEDIATION = "execute_remediation"
    MODIFY_PERMISSIONS = "modify_permissions"


# Tenant-wide actions; every other action requires an authorized case.
TENANT_SCOPED_ACTIONS = frozenset(
    {
        Action.CREATE_CASE,
        Action.READ_REGISTER,
        Action.READ_POLICY,
        Action.READ_AUDIT_LOG,
        Action.RUN_MONITORING,
    }
)
HUMAN_DECISION_ACTIONS = frozenset(
    {Action.APPROVE, Action.REJECT, Action.OVERRIDE, Action.RETURN_FOR_REWORK}
)

_CASE_READS = frozenset(
    {Action.READ_POLICY, Action.READ_VENDOR, Action.READ_EVIDENCE, Action.CALCULATE_SCORE}
)
_HUMAN_READS = _CASE_READS | {Action.READ_REGISTER}

ROLE_PERMISSIONS: dict[Role, frozenset[Action]] = {
    Role.AGENT_SERVICE: _CASE_READS | {Action.CREATE_DRAFT, Action.SUBMIT_FOR_REVIEW},
    Role.RISK_ANALYST: _HUMAN_READS
    | {
        Action.CREATE_CASE,
        Action.RUN_AGENT,
        Action.CREATE_DRAFT,
        Action.SUBMIT_FOR_REVIEW,
        Action.RETURN_FOR_REWORK,
        Action.REQUEST_ACCEPTANCE,
        Action.VERIFY_CLOSURE,
        Action.RUN_MONITORING,
    },
    # A risk owner may ask for an acceptance, but then cannot decide it.
    Role.RISK_OWNER: _HUMAN_READS
    | HUMAN_DECISION_ACTIONS
    | {Action.SUBMIT_FOR_REVIEW, Action.REQUEST_ACCEPTANCE, Action.VERIFY_CLOSURE},
    Role.GRC_LEADER: _HUMAN_READS
    | HUMAN_DECISION_ACTIONS
    | {Action.READ_AUDIT_LOG, Action.VERIFY_CLOSURE, Action.RUN_MONITORING},
    Role.AUDITOR: _HUMAN_READS | {Action.READ_AUDIT_LOG},
}

# Checked at import with explicit raises, so `python -O` cannot strip them.
if ROLE_PERMISSIONS[Role.AGENT_SERVICE] & HUMAN_DECISION_ACTIONS:
    raise RuntimeError("agent_service must not hold human decision permissions")
if any(
    {Action.EXECUTE_REMEDIATION, Action.MODIFY_PERMISSIONS} & perms
    for perms in ROLE_PERMISSIONS.values()
):
    raise RuntimeError("no role may execute remediation or modify permissions")

TOOL_ACTIONS: dict[ToolName, Action] = {
    ToolName.GET_VENDOR_PROFILE: Action.READ_VENDOR,
    ToolName.GET_VENDOR_DOCUMENTS: Action.READ_EVIDENCE,
    ToolName.SEARCH_RISK_POLICY: Action.READ_POLICY,
    ToolName.CALCULATE_RISK_SCORE: Action.CALCULATE_SCORE,
    ToolName.PREDICT_REMEDIATION_DURATION: Action.CALCULATE_SCORE,
    ToolName.GET_RISK_HISTORY: Action.READ_VENDOR,
    ToolName.CREATE_RISK_DRAFT: Action.CREATE_DRAFT,
    ToolName.REQUEST_RISK_APPROVAL: Action.SUBMIT_FOR_REVIEW,
}


@dataclass(frozen=True)
class Principal:
    principal_id: str
    tenant_id: str
    role: Role
    authorized_case_ids: frozenset[str] = field(default_factory=frozenset)

    @property
    def is_human(self) -> bool:
        return self.role is not Role.AGENT_SERVICE


@dataclass(frozen=True)
class RequestContext:
    """Trusted scope for one request. Constructed only by the app/auth layer."""

    principal: Principal
    case_id: str | None
    request_id: str
    trace_id: str | None = None


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason: str


class AuthorizationError(PermissionError):
    def __init__(self, decision: AuthorizationDecision) -> None:
        super().__init__(decision.reason)
        self.decision = decision


def authorize(
    principal: Principal, action: Action, *, tenant_id: str, case_id: str | None
) -> AuthorizationDecision:
    permissions = ROLE_PERMISSIONS.get(principal.role)
    if permissions is None:
        return AuthorizationDecision(False, "unknown role")
    if principal.tenant_id != tenant_id:
        return AuthorizationDecision(False, "tenant mismatch")
    if action not in TENANT_SCOPED_ACTIONS:
        if case_id is None:
            return AuthorizationDecision(False, "case-scoped action requires a case")
        if case_id not in principal.authorized_case_ids:
            return AuthorizationDecision(False, "case not authorized for principal")
    if action not in permissions:
        return AuthorizationDecision(False, f"role {principal.role} lacks {action}")
    return AuthorizationDecision(True, "allowed")


def require(principal: Principal, action: Action, *, tenant_id: str, case_id: str | None) -> None:
    decision = authorize(principal, action, tenant_id=tenant_id, case_id=case_id)
    if not decision.allowed:
        raise AuthorizationError(decision)


@dataclass(frozen=True)
class ScopedToolCall:
    """A tool call whose scope is bound from trusted context, never from model arguments."""

    tool_name: ToolName
    tenant_id: str
    case_id: str | None
    principal_id: str
    arguments: ToolCallArgs


def bind_tool_call(
    context: RequestContext,
    tool_name: ToolName,
    raw_arguments: dict[str, Any],
) -> ScopedToolCall:
    """Validate model-generated arguments and bind trusted scope. Raises on any violation."""
    injected = set(raw_arguments) & RESERVED_SCOPE_FIELDS
    if injected:
        raise AuthorizationError(
            AuthorizationDecision(False, f"scope fields in tool arguments: {sorted(injected)}")
        )
    principal = context.principal
    require(
        principal, TOOL_ACTIONS[tool_name], tenant_id=principal.tenant_id, case_id=context.case_id
    )
    try:
        arguments = TOOL_ARGS[tool_name].model_validate(raw_arguments)
    except ValidationError as exc:
        raise AuthorizationError(
            AuthorizationDecision(False, f"invalid tool arguments: {exc.error_count()} error(s)")
        ) from exc
    return ScopedToolCall(
        tool_name=tool_name,
        tenant_id=principal.tenant_id,
        case_id=context.case_id,
        principal_id=principal.principal_id,
        arguments=arguments,
    )
