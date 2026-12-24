"""Heuristic risk score: inherent risk reduced by control effectiveness, plus points for recent
incidents and open findings, then policy floors.

Only the fields used here can move a tier. Vendor name, country and category are not among them.
"""

from __future__ import annotations

from collections.abc import Mapping

from riskguard.rules.policy import RiskPolicy, default_policy
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.risk import (
    ControlFamily,
    FindingStatus,
    RiskTier,
    VendorHistory,
    VendorProfile,
    apply_tier_floor,
)


class RiskScore(StrictModel):
    policy_version: Identifier
    inherent: float
    control_effectiveness: float
    residual: float
    score_tier: RiskTier
    tier: RiskTier  # after floors
    drivers: dict[str, float]  # points each input adds to the inherent score
    history_points: dict[str, float]
    floors_applied: list[Identifier]


def score_vendor(
    vendor: VendorProfile,
    controls: Mapping[ControlFamily, FindingStatus],
    history: VendorHistory,
    policy: RiskPolicy | None = None,
) -> RiskScore:
    if not controls:
        raise ValueError("at least one control family is required")
    policy = policy or default_policy()
    weights, levels = policy.inherent_weights, policy.levels
    drivers = {
        "data_sensitivity": 100
        * weights.data_sensitivity
        * levels.data_sensitivity[vendor.data_sensitivity],
        "access_level": 100 * weights.access_level * levels.access_level[vendor.access_level],
        "criticality": 100 * weights.criticality * levels.criticality[vendor.criticality],
    }
    inherent = sum(drivers.values())
    effectiveness = sum(policy.control_credit[s] for s in controls.values()) / len(controls)
    history_points = {
        "incidents_12m": policy.history_points.incidents_12m.points(history.incidents_12m),
        "open_findings": policy.history_points.open_findings.points(history.open_findings),
    }
    residual = min(
        100.0,
        inherent * (1 - policy.max_control_reduction * effectiveness)
        + sum(history_points.values()),
    )

    score_tier = RiskTier.LOW
    for tier in list(RiskTier)[1:]:
        if residual >= policy.tier_thresholds[tier]:
            score_tier = tier

    tier, applied = score_tier, []
    for floor in policy.floors:
        if floor.data_sensitivity and vendor.data_sensitivity not in floor.data_sensitivity:
            continue
        if floor.access_level and vendor.access_level not in floor.access_level:
            continue
        if any(
            status in floor.status and floor.control_family in (None, family)
            for family, status in controls.items()
        ):
            raised = apply_tier_floor(floor.tier, tier)
            if raised is not tier:
                applied.append(floor.id)
            tier = raised
    return RiskScore(
        policy_version=policy.version,
        inherent=round(inherent, 2),
        control_effectiveness=round(effectiveness, 4),
        residual=round(residual, 2),
        score_tier=score_tier,
        tier=tier,
        drivers={k: round(v, 2) for k, v in drivers.items()},
        history_points=history_points,
        floors_applied=applied,
    )
