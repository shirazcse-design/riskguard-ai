"""Versioned risk policy. Weights and thresholds live in data, never in code."""

from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from riskguard.config import REPO_ROOT
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.risk import (
    AccessLevel,
    ControlFamily,
    Criticality,
    DataSensitivity,
    EvidenceType,
    FindingStatus,
    RiskTier,
)

POLICY_FILE = REPO_ROOT / "data/policies/risk_policy.json"
Weight = float


class InherentWeights(StrictModel):
    data_sensitivity: Weight = Field(ge=0, le=1)
    access_level: Weight = Field(ge=0, le=1)
    criticality: Weight = Field(ge=0, le=1)


class Levels(StrictModel):
    data_sensitivity: dict[DataSensitivity, float]
    access_level: dict[AccessLevel, float]
    criticality: dict[Criticality, float]


class Requirement(StrictModel):
    fact: str
    op: Literal["is_true", "max", "min"]
    value: float | None = None
    text: str

    def check(self, observed: object) -> bool | None:
        """True or False when the fact is well typed, None when it cannot be evaluated."""
        if self.op == "is_true":
            return observed if isinstance(observed, bool) else None
        if isinstance(observed, bool) or not isinstance(observed, int | float):
            return None
        return observed <= self.value if self.op == "max" else observed >= self.value


class Floor(StrictModel):
    id: Identifier
    tier: RiskTier
    data_sensitivity: list[DataSensitivity] | None = None
    access_level: list[AccessLevel] | None = None
    control_family: ControlFamily | None = None
    status: list[FindingStatus]


class PointRule(StrictModel):
    per_item: float = Field(ge=0)
    max: float = Field(ge=0)

    def points(self, count: int) -> float:
        return min(self.max, self.per_item * count)


class HistoryPoints(StrictModel):
    """Added after control credit, so good controls cannot cancel a poor record."""

    incidents_12m: PointRule
    open_findings: PointRule


class RiskPolicy(StrictModel):
    version: Identifier
    effective_date: date
    status: str
    inherent_weights: InherentWeights
    levels: Levels
    control_credit: dict[FindingStatus, float]
    max_control_reduction: float = Field(ge=0, le=1)
    history_points: HistoryPoints
    tier_thresholds: dict[RiskTier, float]
    floors: list[Floor]
    requirements: dict[ControlFamily, list[Requirement]]
    independent_evidence_types: list[EvidenceType]

    @model_validator(mode="after")
    def _complete(self) -> RiskPolicy:
        if abs(sum(self.inherent_weights.model_dump().values()) - 1) > 1e-9:
            raise ValueError("inherent weights must sum to 1")
        for enum, mapping in (
            (DataSensitivity, self.levels.data_sensitivity),
            (AccessLevel, self.levels.access_level),
            (Criticality, self.levels.criticality),
            (FindingStatus, self.control_credit),
            (ControlFamily, self.requirements),
        ):
            if set(mapping) != set(enum):
                raise ValueError(f"policy must cover every {enum.__name__}")
        cuts = [self.tier_thresholds.get(t) for t in list(RiskTier)[1:]]
        if None in cuts or cuts != sorted(set(cuts)):
            raise ValueError("tier thresholds must cover and increase with each tier")
        return self


def load_policy(path: Path = POLICY_FILE) -> RiskPolicy:
    return RiskPolicy.model_validate(json.loads(path.read_text()))


@lru_cache(maxsize=1)
def default_policy() -> RiskPolicy:
    return load_policy()
