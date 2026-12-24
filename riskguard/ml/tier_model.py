"""UC2: supervised risk-tier model, compared with the heuristic score.

Advisory only: `apply_tier_floor` stops it from lowering the rules' tier. Vendor name and
country are not features. Models are refit from the versioned data (well under a second), so no
pickled model is stored or loaded.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from riskguard.datagen.build import load
from riskguard.datagen.history import TierRecord
from riskguard.rules.scoring import score_vendor
from riskguard.schemas.evaluation import DatasetSplit
from riskguard.schemas.risk import (
    AccessLevel,
    ControlFamily,
    Criticality,
    DataSensitivity,
    FindingStatus,
    RiskTier,
    VendorCategory,
    VendorHistory,
    VendorProfile,
)

MODEL_VERSION = "tier-v1"
TIERS = [t.value for t in RiskTier]


def features(
    *,
    category: VendorCategory,
    data_sensitivity: DataSensitivity,
    access_level: AccessLevel,
    criticality: Criticality,
    gap_share: float,
    unresolved_share: float,
    incidents_12m: int,
    open_findings: int,
    months_since_audit: int,
) -> dict[str, Any]:
    exposure = (
        list(DataSensitivity).index(data_sensitivity)
        + list(AccessLevel).index(access_level)
        + list(Criticality).index(criticality)
    ) / 9
    return {
        "category": category.value,
        "sensitivity": list(DataSensitivity).index(data_sensitivity),
        "access": list(AccessLevel).index(access_level),
        "criticality": list(Criticality).index(criticality),
        # Shares, not counts: history covers five controls, a case may cover fewer.
        "gap_share": gap_share,
        "unresolved_share": unresolved_share,
        "exposure_x_gaps": exposure * gap_share,
        "incidents": incidents_12m,
        "open_findings": open_findings,
        "audit_age": months_since_audit,
    }


def record_features(r: TierRecord) -> dict[str, Any]:
    n = len(ControlFamily)
    return features(
        category=r.category, data_sensitivity=r.data_sensitivity, access_level=r.access_level,
        criticality=r.criticality, gap_share=len(r.gap_families) / n,
        unresolved_share=len(r.unresolved_families) / n, incidents_12m=r.incidents_12m,
        open_findings=r.open_findings, months_since_audit=r.months_since_audit,
    )  # fmt: skip


def heuristic_tier(r: TierRecord) -> RiskTier:
    """The policy score on the same record, for a like-for-like comparison."""
    vendor = VendorProfile(
        vendor_id=r.vendor_id, tenant_id="history", name=r.vendor_id, category=r.category,
        data_sensitivity=r.data_sensitivity, access_level=r.access_level, criticality=r.criticality,
    )  # fmt: skip
    status = {f: FindingStatus.CONTROL_EFFECTIVE for f in ControlFamily}
    status |= dict.fromkeys(r.gap_families, FindingStatus.CONTROL_GAP)
    status |= dict.fromkeys(r.unresolved_families, FindingStatus.INSUFFICIENT_EVIDENCE)
    history = VendorHistory(
        incidents_12m=r.incidents_12m, open_findings=r.open_findings,
        months_since_audit=r.months_since_audit,
    )  # fmt: skip
    return score_vendor(vendor, status, history).tier


def candidates() -> dict[str, Pipeline]:
    def pipe(*steps) -> Pipeline:
        return Pipeline([("vec", DictVectorizer(sparse=False)), *steps])

    out = {
        f"logistic(alpha={alpha:g})": pipe(
            ("scale", StandardScaler()),
            ("model", LogisticRegression(alpha=alpha, max_iter=2000, class_weight="balanced")),
        )
        for alpha in (10.0, 1.0, 0.1)
    }
    for leaf in (1, 4):
        out[f"random_forest(leaf={leaf})"] = pipe(
            (
                "model",
                RandomForestClassifier(
                    n_estimators=200, min_samples_leaf=leaf, class_weight="balanced", random_state=0
                ),
            )
        )
    return out


def development_records() -> list[TierRecord]:
    return [r for r in load("tier_history") if r.split is DatasetSplit.DEVELOPMENT]


def cross_validate(records: list[TierRecord]) -> dict[str, float]:
    """Mean macro F1 over five folds, keeping each vendor in one fold."""
    x = [record_features(r) for r in records]
    y = np.array([r.tier.value for r in records])
    groups = [r.vendor_id for r in records]
    scores = {}
    for name, model in candidates().items():
        folds = []
        for train, test in GroupKFold(5).split(x, y, groups):
            model.fit([x[i] for i in train], y[train])
            predicted = model.predict([x[i] for i in test])
            folds.append(f1_score(y[test], predicted, average="macro", zero_division=0))
        scores[name] = float(np.mean(folds))
    return scores


@lru_cache(maxsize=1)
def trained() -> tuple[str, Pipeline]:
    """The candidate with the best development score, fitted on development data only."""
    records = development_records()
    scores = cross_validate(records)
    best = max(scores, key=scores.get)
    model = candidates()[best]
    model.fit([record_features(r) for r in records], [r.tier.value for r in records])
    return best, model
