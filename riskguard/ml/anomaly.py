"""UC3: unusual vendor activity. Isolation Forest against a fixed threshold.

Both see the same inputs: each week's activity relative to that vendor's own previous eight weeks.
A score is a prompt to look, never proof of a problem (Vendor Monitoring Standard, section 3).
"""

from __future__ import annotations

import math
from collections import defaultdict
from functools import lru_cache
from statistics import median
from typing import Any

import numpy as np
from sklearn.ensemble import IsolationForest

from riskguard.datagen.build import load
from riskguard.datagen.monitoring import ActivityWeek
from riskguard.schemas.evaluation import DatasetSplit

MODEL_VERSION = "anomaly-v1"
TRAILING_WEEKS = 8
FIXED_RATIO = 3.0  # alert when any measure is 3 times, or a third of, the vendor's normal
MEASURES = ("logins", "failed_logins", "data_out_gb")


def with_features(rows: list[ActivityWeek]) -> list[tuple[ActivityWeek, list[float]]]:
    """Log ratios to the vendor's trailing median. Weeks without enough history are skipped."""
    by_vendor: dict[str, list[ActivityWeek]] = defaultdict(list)
    for row in rows:
        by_vendor[row.vendor_id].append(row)
    out = []
    for weeks in by_vendor.values():
        weeks = sorted(weeks, key=lambda r: r.week)
        for n in range(TRAILING_WEEKS, len(weeks)):
            past = weeks[n - TRAILING_WEEKS : n]
            ratios = [
                math.log(
                    (getattr(weeks[n], m) + 1) / (median(getattr(p, m) for p in past) + 1)
                )
                for m in MEASURES
            ]  # fmt: skip
            # Failed logins and data out per login: a busy week moves all three together.
            out.append((weeks[n], [*ratios, ratios[1] - ratios[0], ratios[2] - ratios[0]]))
    return out


def fixed_scores(features: list[list[float]]) -> np.ndarray:
    return np.array([max(abs(v) for v in f[: len(MEASURES)]) for f in features])


@lru_cache(maxsize=1)
def trained() -> tuple[IsolationForest, float]:
    """Fit on development vendors without labels. The cut-off flags the most unusual 4%."""
    rows = [r for r in load("activity_history") if r.split is DatasetSplit.DEVELOPMENT]
    x = [f for _, f in with_features(rows)]
    model = IsolationForest(n_estimators=200, random_state=0).fit(x)
    return model, float(np.quantile(-model.score_samples(x), 0.96))


def forest_scores(features: list[list[float]]) -> np.ndarray:
    return -trained()[0].score_samples(features)


def _measure(scores: np.ndarray, truth: np.ndarray, cutoff: float) -> dict[str, Any]:
    k = int(truth.sum())
    top = np.argsort(-scores, kind="stable")[:k]
    flagged = scores >= cutoff
    return {
        "k": k,
        "hits_at_k": int(truth[top].sum()),
        "flagged": int(flagged.sum()),
        "true_alerts": int((flagged & truth).sum()),
        "false_alerts": int((flagged & ~truth).sum()),
        "weeks": len(truth),
    }


def compare(split: DatasetSplit = DatasetSplit.CALIBRATION) -> dict[str, dict[str, Any]]:
    data = with_features([r for r in load("activity_history") if r.split is split])
    truth = np.array([r.injected_anomaly for r, _ in data])
    x = [f for _, f in data]
    return {
        "fixed threshold": _measure(fixed_scores(x), truth, math.log(FIXED_RATIO)),
        "isolation forest": _measure(forest_scores(x), truth, trained()[1]),
    }
