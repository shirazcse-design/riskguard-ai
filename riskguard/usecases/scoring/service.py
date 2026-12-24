"""UC2: risk scoring and quantification for one case.

Order is fixed (RG-02): rules assess each control, the policy score sets the tier floor, then ML
adds an advisory tier and a remediation estimate for each confirmed gap. The tier shown for
review is the higher of the two. Disagreement and undecided controls are explained, not hidden.
"""

from __future__ import annotations

import math

from riskguard.ml import remediation_model, tier_model
from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.rules.engine import RuleOutcome, assess_control
from riskguard.rules.policy import RiskPolicy, default_policy
from riskguard.rules.scoring import RiskScore, score_vendor
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.evaluation import CaseBundle
from riskguard.schemas.risk import ControlFamily, FindingStatus, RiskTier, apply_tier_floor


class DurationEstimate(StrictModel):
    control_family: ControlFamily
    days: int
    typical_error_days: float  # cross-validated mean absolute error
    model: str


class ScoringResult(StrictModel):
    case_id: Identifier
    policy_version: Identifier
    controls: list[RuleOutcome]
    heuristic: RiskScore
    ml_tier: RiskTier
    ml_probability: float
    ml_model: str
    proposed_tier: RiskTier
    decision_path: list[str]
    escalation_reasons: list[str]
    remediation: list[DurationEstimate]
    needs_human_review: bool = True  # always: no tier is final without a person


def score_case(
    bundle: CaseBundle, *, policy: RiskPolicy | None = None, tracer: Tracer | None = None
) -> ScoringResult:
    policy, tracer = policy or default_policy(), tracer or NoopTracer()
    vendor, history, case = bundle.vendor, bundle.history, bundle.case
    if vendor.vendor_id != case.scope.vendor_id or vendor.tenant_id != case.tenant_id:
        raise ValueError("vendor does not match the case scope")

    with tracer.span(
        "uc2-scoring",
        as_type="agent",
        input={"case_id": case.case_id, "evidence_ids": [e.evidence_id for e in bundle.evidence]},
        metadata={"use_case": "uc2", "policy_version": policy.version},
    ) as root:
        with tracer.span("rules.assess_controls", as_type="guardrail") as span:
            outcomes = [
                assess_control(case, family, bundle.evidence, bundle.scenario.as_of, policy)
                for family in case.scope.control_families
            ]
            span.update(output={o.control_family.value: o.status.value for o in outcomes})
        controls = {o.control_family: o.status for o in outcomes}
        heuristic = score_vendor(vendor, controls, policy)

        with tracer.span("ml.predict", as_type="tool") as span:
            name, model = tier_model.trained()
            share = {
                s: sum(c is s for c in controls.values()) / len(controls) for s in FindingStatus
            }
            row = tier_model.features(
                category=vendor.category, data_sensitivity=vendor.data_sensitivity,
                access_level=vendor.access_level, criticality=vendor.criticality,
                gap_share=share[FindingStatus.CONTROL_GAP],
                unresolved_share=share[FindingStatus.INSUFFICIENT_EVIDENCE],
                incidents_12m=history.incidents_12m, open_findings=history.open_findings,
                months_since_audit=history.months_since_audit,
            )  # fmt: skip
            probabilities = dict(zip(model.classes_, model.predict_proba([row])[0], strict=True))
            ml_tier = RiskTier(max(probabilities, key=probabilities.get))
            span.update(output={"tier": ml_tier.value, "model": name})

        remediation = []
        gaps = [f for f, status in controls.items() if status is FindingStatus.CONTROL_GAP]
        if gaps:
            reg_name, regressor, error = remediation_model.trained()
            for family in gaps:
                days = regressor.predict(
                    [
                        remediation_model.features(
                            family=family,
                            category=vendor.category,
                            criticality=vendor.criticality,
                            open_findings=history.open_findings,
                        )
                    ]
                )[0]
                remediation.append(
                    DurationEstimate(
                        control_family=family,
                        days=max(1, math.ceil(days)),
                        typical_error_days=round(error, 1),
                        model=f"{remediation_model.MODEL_VERSION}:{reg_name}",
                    )
                )

        proposed = apply_tier_floor(heuristic.tier, ml_tier)
        reasons = [
            f"{o.control_family.value}: {o.escalation_reason}" for o in outcomes if not o.finding
        ]
        if ml_tier.rank > heuristic.tier.rank:
            reasons.append(f"ML suggests {ml_tier}, above the policy tier {heuristic.tier}.")
        elif ml_tier.rank < heuristic.tier.rank:
            reasons.append(f"ML suggests {ml_tier}; the policy tier {heuristic.tier} stands.")
        result = ScoringResult(
            case_id=case.case_id, policy_version=policy.version, controls=outcomes,
            heuristic=heuristic, ml_tier=ml_tier,
            ml_probability=round(float(probabilities[ml_tier.value]), 3),
            ml_model=f"{tier_model.MODEL_VERSION}:{name}", proposed_tier=proposed,
            decision_path=["rules", "ml"], escalation_reasons=reasons, remediation=remediation,
        )  # fmt: skip
        root.update(
            output={
                "heuristic_tier": heuristic.tier.value,
                "ml_tier": ml_tier.value,
                "proposed_tier": proposed.value,
            }
        )
        return result
