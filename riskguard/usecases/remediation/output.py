"""What the UC5 agent returns. Untrusted until `verify_plan` accepts it. It never sets dates."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from riskguard.schemas.common import StrictModel
from riskguard.schemas.risk import ControlFamily
from riskguard.usecases.assessment.output import Quote


class Treatment(StrEnum):
    MITIGATE = "MITIGATE"
    TRANSFER = "TRANSFER"
    AVOID = "AVOID"
    ACCEPT = "ACCEPT"


class MilestoneDraft(StrictModel):
    title: str
    kind: Literal["work", "verification"]
    percent_of_time: int  # share of the time available; RiskGuard turns it into a date


class TreatmentDraft(StrictModel):
    control: ControlFamily
    treatment: Treatment
    action: str
    owner_id: str
    milestones: list[MilestoneDraft]
    interim_control: str
    closure_evidence: str
    citations: list[Quote]


class PlanOutput(StrictModel):
    summary: str
    items: list[TreatmentDraft]
    unresolved_questions: list[str]
