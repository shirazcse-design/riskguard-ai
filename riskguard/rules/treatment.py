"""Deadlines, acceptance limits and owners. Numbers restate the approved standards in the corpus."""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

from pydantic import Field

from riskguard.config import REPO_ROOT
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.risk import ControlFamily, RiskTier


class Owner(StrictModel):
    owner_id: Identifier
    title: str
    controls: list[ControlFamily]


class TreatmentPolicy(StrictModel):
    version: Identifier
    remediation_days: dict[RiskTier, int]
    acceptance_max_days: dict[RiskTier, int]
    duplicate_event_days: int = Field(ge=1)
    alert_business_days: dict[RiskTier, int]
    evaluation_max_age_days: int
    trace_retention_max_days: int
    owners: list[Owner]


@lru_cache(maxsize=1)
def treatment_policy() -> TreatmentPolicy:
    path = REPO_ROOT / "data/policies/treatment_policy.json"
    return TreatmentPolicy.model_validate_json(path.read_text())


def add_business_days(start: date, days: int) -> date:
    """Weekends are skipped; public holidays are not modelled."""
    current = start
    while days:
        current += timedelta(days=1)
        days -= current.weekday() < 5
    return current
