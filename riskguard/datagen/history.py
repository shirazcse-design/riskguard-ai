"""Synthetic history for UC2: past vendor tiers and past remediation durations.

Labels come from documented formulas plus noise. A model that recovers them shows the pipeline
works; it says nothing about predicting real vendors. The tier formula deliberately includes
signals the heuristic score ignores (incidents, open findings, audit age), so ML has something
to add by construction.
"""

from __future__ import annotations

import math
import random

from pydantic import Field

from riskguard.evals.splits import hash_split
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.evaluation import DatasetSplit
from riskguard.schemas.risk import (
    AccessLevel,
    ControlFamily,
    Criticality,
    DataSensitivity,
    RiskTier,
    VendorCategory,
)

TIER_VENDORS, REMEDIATION_VENDORS = 200, 120


class TierRecord(StrictModel):
    """One past assessment covering all five control families."""

    record_id: Identifier
    vendor_id: Identifier
    split: DatasetSplit
    category: VendorCategory
    data_sensitivity: DataSensitivity
    access_level: AccessLevel
    criticality: Criticality
    gap_families: list[ControlFamily]
    unresolved_families: list[ControlFamily]
    incidents_12m: int = Field(ge=0)
    open_findings: int = Field(ge=0)
    months_since_audit: int = Field(ge=0)
    tier: RiskTier


class RemediationRecord(StrictModel):
    record_id: Identifier
    vendor_id: Identifier
    split: DatasetSplit
    control_family: ControlFamily
    category: VendorCategory
    criticality: Criticality
    open_findings: int = Field(ge=0)
    days: int = Field(ge=1)


def build_tier_history() -> list[TierRecord]:
    rng = random.Random("tier-history-v1")  # noqa: S311 # nosec B311 - synthetic data
    records = []
    for v in range(TIER_VENDORS):
        vendor_id = f"hist-{v:03d}"
        category = rng.choice(list(VendorCategory))
        sensitivity = rng.choice(list(DataSensitivity))
        access = rng.choice(list(AccessLevel))
        criticality = rng.choice(list(Criticality))
        quirk = rng.gauss(0, 3)
        for n in range(3):
            gaps = min(5, int(rng.expovariate(0.9)))
            unresolved = min(5 - gaps, int(rng.expovariate(1.1)))
            order = rng.sample(list(ControlFamily), 5)
            incidents = min(4, int(rng.expovariate(1.2)))
            open_findings = rng.randint(0, 8)
            months = rng.randint(1, 26)
            exposure = (
                13 * list(DataSensitivity).index(sensitivity)
                + 7 * list(AccessLevel).index(access)
                + 10 * list(Criticality).index(criticality)
            ) / 90  # 0..1
            latent = (
                100 * exposure * (0.38 + 0.11 * gaps + 0.05 * unresolved)
                + 5 * incidents + 1.0 * open_findings + 0.35 * max(0, months - 12)
                + quirk + rng.gauss(0, 3)
            )  # fmt: skip
            tier = (
                RiskTier.CRITICAL if latent >= 65
                else RiskTier.HIGH if latent >= 45
                else RiskTier.MODERATE if latent >= 25
                else RiskTier.LOW
            )  # fmt: skip
            records.append(
                TierRecord(
                    record_id=f"{vendor_id}-{n}", vendor_id=vendor_id, split=hash_split(vendor_id),
                    category=category, data_sensitivity=sensitivity, access_level=access,
                    criticality=criticality, gap_families=order[:gaps],
                    unresolved_families=order[gaps : gaps + unresolved],
                    incidents_12m=incidents, open_findings=open_findings,
                    months_since_audit=months, tier=tier,
                )
            )  # fmt: skip
    return records


_BASE_DAYS = {
    ControlFamily.ACCESS_CONTROL: 21, ControlFamily.ENCRYPTION: 45,
    ControlFamily.INCIDENT_RESPONSE: 30, ControlFamily.BUSINESS_CONTINUITY: 60,
    ControlFamily.SUBPROCESSOR_MANAGEMENT: 28,
}  # fmt: skip
_CATEGORY_FACTOR = {
    VendorCategory.SAAS: 0.9, VendorCategory.CLOUD_HOSTING: 1.0,
    VendorCategory.DATA_PROCESSOR: 1.25,
}  # fmt: skip


def build_remediation_history() -> list[RemediationRecord]:
    rng = random.Random("remediation-history-v1")  # noqa: S311 # nosec B311 - synthetic data
    records = []
    for v in range(REMEDIATION_VENDORS):
        vendor_id = f"rem-{v:03d}"
        category = rng.choice(list(VendorCategory))
        criticality = rng.choice(list(Criticality))
        pace = rng.gauss(0, 0.1)
        for n in range(4):
            family = rng.choice(list(ControlFamily))
            backlog = rng.randint(0, 8)
            urgency = 1.15 - 0.12 * list(Criticality).index(criticality)
            days = (
                _BASE_DAYS[family] * _CATEGORY_FACTOR[category] * urgency * (1 + 0.05 * backlog)
                * math.exp(pace + rng.gauss(0, 0.2))
            )  # fmt: skip
            records.append(
                RemediationRecord(
                    record_id=f"{vendor_id}-{n}", vendor_id=vendor_id, split=hash_split(vendor_id),
                    control_family=family, category=category, criticality=criticality,
                    open_findings=backlog, days=max(1, round(days)),
                )
            )  # fmt: skip
    return records
