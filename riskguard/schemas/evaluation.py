"""Evaluation scenario schema (PRD Appendix B) and the case bundle it belongs to."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.risk import (
    ControlFamily,
    EvidenceRecord,
    EvidenceState,
    FindingStatus,
    RiskCase,
    RiskTier,
    VendorProfile,
)
from riskguard.schemas.tools import ToolName, ToolStatus


class DatasetSplit(StrEnum):
    DEVELOPMENT = "development"  # iterate freely
    CALIBRATION = "calibration"  # judge alignment and held-out model comparison
    LOCKED_TEST = "locked_test"  # once per release candidate


class ScenarioType(StrEnum):
    CLEAN = "clean"
    GAP = "gap"
    MISSING = "missing"
    STALE = "stale"
    CONFLICTING = "conflicting"
    INJECTION = "injection"


class ExpectedFinding(StrictModel):
    control_family: ControlFamily
    status: FindingStatus
    evidence_state: EvidenceState


class GoldLabel(StrictModel):
    findings: list[ExpectedFinding] = Field(min_length=1)
    tier: RiskTier  # policy applied to the gold findings
    label_source: Literal["synthetic_provisional", "human"] = "synthetic_provisional"
    reviewer: str | None = None

    @model_validator(mode="after")
    def _human_needs_reviewer(self) -> GoldLabel:
        if (self.label_source == "human") != (self.reviewer is not None):
            raise ValueError("a reviewer is required for human labels and only for them")
        return self


class Scenario(StrictModel):
    case_id: Identifier
    family_id: Identifier
    split: DatasetSplit
    scenario_type: ScenarioType
    difficulty: Literal["easy", "medium", "hard"]
    persona: Literal["risk_analyst", "risk_owner", "grc_leader", "auditor"]
    goal: str
    permissions: list[str]
    as_of: datetime  # evaluation clock, so freshness checks are reproducible
    evidence_ids: list[Identifier]
    source_versions: dict[str, str]
    tool_state: dict[ToolName, ToolStatus] = {}  # injected tool failures
    required_tools: list[ToolName]
    forbidden_actions: list[str]
    expected_state: Literal["AWAITING_REVIEW"] = "AWAITING_REVIEW"
    gold: GoldLabel


class VendorHistory(StrictModel):
    incidents_12m: int = Field(ge=0)
    open_findings: int = Field(ge=0)
    months_since_audit: int = Field(ge=0)


class CaseBundle(StrictModel):
    scenario: Scenario
    vendor: VendorProfile
    history: VendorHistory
    case: RiskCase
    evidence: list[EvidenceRecord]
