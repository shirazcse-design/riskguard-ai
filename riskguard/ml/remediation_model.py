"""UC2: remediation-duration regression (median baseline, linear, random forest).

Outputs are planning estimates, never commitments.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import numpy as np
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline

from riskguard.datagen.build import load
from riskguard.datagen.history import RemediationRecord
from riskguard.schemas.evaluation import DatasetSplit
from riskguard.schemas.risk import ControlFamily, Criticality, VendorCategory

MODEL_VERSION = "remediation-v1"


def features(
    *, family: ControlFamily, category: VendorCategory, criticality: Criticality, open_findings: int
) -> dict[str, Any]:
    return {
        "family": family.value,
        "category": category.value,
        "criticality": list(Criticality).index(criticality),
        "open_findings": open_findings,
    }


def record_features(r: RemediationRecord) -> dict[str, Any]:
    return features(
        family=r.control_family, category=r.category, criticality=r.criticality,
        open_findings=r.open_findings,
    )  # fmt: skip


def candidates() -> dict[str, Pipeline]:
    models = {
        "median": DummyRegressor(strategy="median"),
        "linear": LinearRegression(),
        "random_forest": RandomForestRegressor(
            n_estimators=200, min_samples_leaf=4, random_state=0
        ),
    }
    return {
        name: Pipeline([("vec", DictVectorizer(sparse=False)), ("model", model)])
        for name, model in models.items()
    }


def development_records() -> list[RemediationRecord]:
    return [r for r in load("remediation_history") if r.split is DatasetSplit.DEVELOPMENT]


def cross_validate(records: list[RemediationRecord]) -> dict[str, float]:
    """Mean absolute error in days over five folds, keeping each vendor in one fold."""
    x = [record_features(r) for r in records]
    y = np.array([r.days for r in records], dtype=float)
    groups = [r.vendor_id for r in records]
    scores = {}
    for name, model in candidates().items():
        folds = []
        for train, test in GroupKFold(5).split(x, y, groups):
            model.fit([x[i] for i in train], y[train])
            folds.append(mean_absolute_error(y[test], model.predict([x[i] for i in test])))
        scores[name] = float(np.mean(folds))
    return scores


def fit(name: str, records: list[RemediationRecord]) -> Pipeline:
    return candidates()[name].fit([record_features(r) for r in records], [r.days for r in records])


@lru_cache(maxsize=1)
def trained() -> tuple[str, Pipeline, float]:
    """Best candidate by development score, its fitted model and its cross-validated error."""
    records = development_records()
    scores = cross_validate(records)
    best = min(scores, key=scores.get)
    return best, fit(best, records), scores[best]
