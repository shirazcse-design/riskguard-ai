"""Typed MCP tool contracts (PRD §10).

Model-generated arguments are untrusted. They say what to read, never who is asking or which
tenant or case is in scope; `guardrails.authorization.bind_tool_call` binds that from context.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, model_validator

from riskguard.schemas.common import Identifier, StrictModel, utcnow
from riskguard.schemas.risk import ControlFamily, EvidenceType


class ToolName(StrEnum):
    GET_VENDOR_PROFILE = "get_vendor_profile"
    GET_VENDOR_DOCUMENTS = "get_vendor_documents"
    SEARCH_RISK_POLICY = "search_risk_policy"
    CALCULATE_RISK_SCORE = "calculate_risk_score"
    PREDICT_REMEDIATION_DURATION = "predict_remediation_duration"
    GET_RISK_HISTORY = "get_risk_history"
    CREATE_RISK_DRAFT = "create_risk_draft"
    REQUEST_RISK_APPROVAL = "request_risk_approval"


DRAFT_WRITE_TOOLS = frozenset({ToolName.CREATE_RISK_DRAFT, ToolName.REQUEST_RISK_APPROVAL})
READ_ONLY_TOOLS = frozenset(ToolName) - DRAFT_WRITE_TOOLS

# Identity and authorization scope: only ever taken from trusted context.
RESERVED_SCOPE_FIELDS: frozenset[str] = frozenset(
    {"tenant_id", "case_id", "principal", "principal_id", "user_id", "role", "roles",
     "permissions", "authorized_case_ids", "actor_id"}
)  # fmt: skip


class ToolCallArgs(StrictModel):
    """Base for model-supplied arguments. Subclasses may not declare scope fields."""

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        declared = set(cls.model_fields) & RESERVED_SCOPE_FIELDS
        if declared:
            raise TypeError(f"{cls.__name__} must not declare scope fields: {sorted(declared)}")


class GetVendorProfileArgs(ToolCallArgs):
    pass  # the vendor is fixed by the case in scope


class GetVendorDocumentsArgs(ToolCallArgs):
    control_family: ControlFamily | None = None
    evidence_types: list[EvidenceType] = []


class SearchRiskPolicyArgs(ToolCallArgs):
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=10)


class CalculateRiskScoreArgs(ToolCallArgs):
    pass  # computed from stored facts, so the model cannot supply its own inputs


class PredictRemediationDurationArgs(ToolCallArgs):
    control_family: ControlFamily


class GetRiskHistoryArgs(ToolCallArgs):
    limit: int = Field(default=10, ge=1, le=50)


class CreateRiskDraftArgs(ToolCallArgs):
    summary: str = Field(min_length=20, max_length=4000)
    cited_source_ids: list[Identifier] = Field(min_length=1)
    idempotency_key: Identifier


class RequestRiskApprovalArgs(ToolCallArgs):
    draft_id: Identifier
    idempotency_key: Identifier


TOOL_ARGS: dict[ToolName, type[ToolCallArgs]] = {
    ToolName.GET_VENDOR_PROFILE: GetVendorProfileArgs,
    ToolName.GET_VENDOR_DOCUMENTS: GetVendorDocumentsArgs,
    ToolName.SEARCH_RISK_POLICY: SearchRiskPolicyArgs,
    ToolName.CALCULATE_RISK_SCORE: CalculateRiskScoreArgs,
    ToolName.PREDICT_REMEDIATION_DURATION: PredictRemediationDurationArgs,
    ToolName.GET_RISK_HISTORY: GetRiskHistoryArgs,
    ToolName.CREATE_RISK_DRAFT: CreateRiskDraftArgs,
    ToolName.REQUEST_RISK_APPROVAL: RequestRiskApprovalArgs,
}


class ToolStatus(StrEnum):
    OK = "OK"
    ERROR = "ERROR"
    DENIED = "DENIED"
    TIMEOUT = "TIMEOUT"
    NOT_FOUND = "NOT_FOUND"


class ToolError(StrictModel):
    code: str
    message: str = Field(max_length=500)
    retryable: bool = False


class ToolResult(StrictModel):
    tool_call_id: Identifier
    tool_name: ToolName | None  # None only for a call to an unknown tool, always DENIED
    status: ToolStatus
    data: dict[str, Any] | None = None
    error: ToolError | None = None
    source_system: str
    server_version: str
    timestamp: datetime = Field(default_factory=utcnow)
    audit_id: Identifier | None = None
    idempotency_key: Identifier | None = None
    content_trust: Literal["untrusted"] = "untrusted"

    @model_validator(mode="after")
    def _consistency(self) -> ToolResult:
        if self.tool_name is None and self.status is not ToolStatus.DENIED:
            raise ValueError("calls to unknown tools must be DENIED")
        if self.status is ToolStatus.OK:
            if self.data is None or self.error is not None:
                raise ValueError("OK results carry data and no error")
            if self.tool_name in DRAFT_WRITE_TOOLS and not (self.audit_id and self.idempotency_key):
                raise ValueError("draft writes require audit_id and idempotency_key")
        elif self.error is None:
            raise ValueError(f"{self.status} results require an error")
        return self
