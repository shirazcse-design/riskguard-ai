"""Core risk domain: vendors, cases, evidence and findings (RG-01, RG-03, RG-04).

Two rules are enforced by validators rather than by prompts:
- Missing, stale or conflicting evidence is never proof of a control gap.
- Every conclusion cites the evidence that supports it.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from riskguard.schemas.common import Identifier, Sha256Hex, StrictModel, utcnow


class VendorCategory(StrEnum):
    SAAS = "saas"
    CLOUD_HOSTING = "cloud_hosting"
    DATA_PROCESSOR = "data_processor"


class ControlFamily(StrEnum):
    ACCESS_CONTROL = "access_control"
    ENCRYPTION = "encryption"
    INCIDENT_RESPONSE = "incident_response"
    BUSINESS_CONTINUITY = "business_continuity"
    SUBPROCESSOR_MANAGEMENT = "subprocessor_management"


class DataSensitivity(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class AccessLevel(StrEnum):
    NONE = "none"
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"


class Criticality(StrEnum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    MISSION_CRITICAL = "mission_critical"


class RiskTier(StrEnum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

    @property
    def rank(self) -> int:
        return list(RiskTier).index(self)


def apply_tier_floor(floor: RiskTier, suggested: RiskTier) -> RiskTier:
    """ML and LLM layers may raise the rules' tier for review; they can never lower it."""
    return max(floor, suggested, key=lambda tier: tier.rank)


class VendorProfile(StrictModel):
    vendor_id: Identifier
    tenant_id: Identifier
    name: str = Field(min_length=1, max_length=200)
    category: VendorCategory
    data_sensitivity: DataSensitivity
    access_level: AccessLevel
    criticality: Criticality
    country: str | None = None  # descriptive only: must never influence the tier
    is_synthetic: Literal[True] = True


class VendorHistory(StrictModel):
    incidents_12m: int = Field(ge=0)
    open_findings: int = Field(ge=0)
    months_since_audit: int = Field(ge=0)


class CaseStatus(StrEnum):
    INTAKE = "INTAKE"
    IN_PROGRESS = "IN_PROGRESS"
    AWAITING_REVIEW = "AWAITING_REVIEW"
    CLOSED = "CLOSED"
    ABSTAINED = "ABSTAINED"


class CaseScope(StrictModel):
    vendor_id: Identifier
    control_families: list[ControlFamily] = Field(min_length=1)

    @field_validator("control_families")
    @classmethod
    def _unique(cls, value: list[ControlFamily]) -> list[ControlFamily]:
        if len(value) != len(set(value)):
            raise ValueError("control_families must be unique")
        return value


class RiskCase(StrictModel):
    case_id: Identifier
    tenant_id: Identifier
    title: str = Field(min_length=1, max_length=200)
    scope: CaseScope
    requested_by: Identifier
    created_at: datetime = Field(default_factory=utcnow)
    status: CaseStatus = CaseStatus.INTAKE
    data_classification: Literal["synthetic"] = "synthetic"


class EvidenceType(StrEnum):
    QUESTIONNAIRE = "QUESTIONNAIRE"
    AUDIT_REPORT = "AUDIT_REPORT"
    POLICY_DOCUMENT = "POLICY_DOCUMENT"
    CERTIFICATE = "CERTIFICATE"
    INCIDENT_RECORD = "INCIDENT_RECORD"
    CONTRACT = "CONTRACT"


class EvidenceRecord(StrictModel):
    """Evidence text and attributes are untrusted data, never instructions."""

    evidence_id: Identifier
    tenant_id: Identifier
    case_id: Identifier
    vendor_id: Identifier
    control_families: list[ControlFamily] = Field(min_length=1)
    evidence_type: EvidenceType
    observed_at: datetime
    valid_until: datetime | None = None
    source_version: str = Field(min_length=1)
    content: str = Field(min_length=1, max_length=8000)
    content_sha256: Sha256Hex
    attributes: dict[str, Any] = {}
    content_trust: Literal["untrusted"] = "untrusted"
    is_synthetic: Literal[True] = True

    @model_validator(mode="after")
    def _validity_window(self) -> EvidenceRecord:
        if self.valid_until is not None and self.valid_until < self.observed_at:
            raise ValueError("valid_until must not precede observed_at")
        return self

    def is_stale(self, as_of: datetime) -> bool:
        return self.valid_until is not None and as_of > self.valid_until


class EvidenceState(StrEnum):
    SUFFICIENT = "SUFFICIENT"
    MISSING = "MISSING"
    STALE = "STALE"
    CONFLICTING = "CONFLICTING"


class FindingStatus(StrEnum):
    CONTROL_EFFECTIVE = "CONTROL_EFFECTIVE"
    CONTROL_GAP = "CONTROL_GAP"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class NextAction(StrEnum):
    NONE = "NONE"
    REQUEST_EVIDENCE = "REQUEST_EVIDENCE"
    REFRESH_EVIDENCE = "REFRESH_EVIDENCE"
    INVESTIGATE_CONFLICT = "INVESTIGATE_CONFLICT"
    ESCALATE_TO_REVIEWER = "ESCALATE_TO_REVIEWER"
    PLAN_REMEDIATION = "PLAN_REMEDIATION"


class Uncertainty(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class Citation(StrictModel):
    kind: Literal["evidence", "policy"]
    source_id: Identifier
    source_version: str = Field(min_length=1)
    locator: str | None = None
    quote: str = Field(min_length=1, max_length=1000)


DecisionLayer = Literal["rules", "ml", "small_llm", "large_llm", "human"]


class Finding(StrictModel):
    finding_id: Identifier
    case_id: Identifier
    tenant_id: Identifier
    control_family: ControlFamily
    status: FindingStatus
    evidence_state: EvidenceState
    evidence_ids: list[Identifier] = []
    citations: list[Citation] = []
    rationale: str = Field(min_length=1, max_length=2000)
    uncertainty: Uncertainty
    next_action: NextAction
    # RG-02: which layers decided, in order, and why the case left the rules layer.
    decision_path: list[DecisionLayer] = Field(min_length=1)
    escalation_reason: str | None = None
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _consistency(self) -> Finding:
        cited = {c.source_id for c in self.citations if c.kind == "evidence"}
        unknown = cited - set(self.evidence_ids)
        if unknown:
            raise ValueError(f"citations reference evidence not in the finding: {sorted(unknown)}")

        if self.status is FindingStatus.INSUFFICIENT_EVIDENCE:
            if self.evidence_state is EvidenceState.SUFFICIENT:
                raise ValueError("INSUFFICIENT_EVIDENCE contradicts SUFFICIENT evidence")
            if self.next_action is NextAction.NONE:
                raise ValueError("INSUFFICIENT_EVIDENCE requires a next action")
        else:
            if self.evidence_state is not EvidenceState.SUFFICIENT:
                raise ValueError(f"{self.status} requires SUFFICIENT evidence")
            if not cited:
                raise ValueError(f"{self.status} requires at least one evidence citation")
        if self.evidence_state is EvidenceState.CONFLICTING and len(set(self.evidence_ids)) < 2:
            raise ValueError("CONFLICTING requires at least two evidence ids")
        if self.decision_path[0] != "rules":
            raise ValueError("rules must run first")
        if len(self.decision_path) > 1 and not self.escalation_reason:
            raise ValueError("escalation beyond rules requires escalation_reason")
        return self


class CaseFile(StrictModel):
    """Everything the application knows about one case."""

    as_of: datetime  # the clock used for freshness checks
    vendor: VendorProfile
    history: VendorHistory
    case: RiskCase
    evidence: list[EvidenceRecord]

    @model_validator(mode="after")
    def _one_scope(self) -> CaseFile:
        scope = (self.case.tenant_id, self.case.case_id, self.case.scope.vendor_id)
        if (self.vendor.tenant_id, self.vendor.vendor_id) != (scope[0], scope[2]):
            raise ValueError("vendor does not match the case scope")
        if any((e.tenant_id, e.case_id, e.vendor_id) != scope for e in self.evidence):
            raise ValueError("evidence does not match the case scope")
        return self
