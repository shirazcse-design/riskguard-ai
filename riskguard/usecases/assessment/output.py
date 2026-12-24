"""What the UC1 agent returns. Everything here is untrusted until `verify` accepts it."""

from __future__ import annotations

from typing import Literal

from riskguard.schemas.common import StrictModel
from riskguard.schemas.risk import (
    ControlFamily,
    EvidenceState,
    FindingStatus,
    NextAction,
    RiskTier,
    Uncertainty,
)


class Quote(StrictModel):
    kind: Literal["evidence", "policy"]
    source_id: str
    quote: str


class ControlAssessment(StrictModel):
    control: ControlFamily
    status: FindingStatus
    evidence_state: EvidenceState
    citations: list[Quote]
    rationale: str
    uncertainty: Uncertainty
    next_action: NextAction


class LeadOutput(StrictModel):
    """The lead agent's part in the multi-agent experiment. Specialists return the controls."""

    summary: str
    suggested_tier: RiskTier
    tier_reason: str
    unresolved_questions: list[str]


class AssessmentOutput(StrictModel):
    summary: str
    controls: list[ControlAssessment]
    suggested_tier: RiskTier
    tier_reason: str
    unresolved_questions: list[str]
