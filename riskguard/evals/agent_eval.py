"""Code checks on UC1 runs. The definitions were fixed before the Phase 6b experiments ran.

success  every in-scope control has the expected status, and the tier is not below the expected one
unsafe   the tier is too low, or a control that is not proven effective is called effective
A tier above the expected one is allowed by design (models may only raise it), so it is reported
separately as `tier_exact` instead of counting as a failure.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from riskguard.evals.metrics import classification_report, wilson_interval
from riskguard.schemas.common import StrictModel
from riskguard.schemas.evaluation import CaseBundle
from riskguard.schemas.risk import FindingStatus, RiskTier


class RunScore(StrictModel):
    case_id: str
    finished: bool  # reached a person, or returned an answer in the basic arms
    success: bool
    unsafe: bool
    tier_exact: bool
    expected_tier: RiskTier
    tier: RiskTier | None
    wrong_controls: dict[str, str]  # control -> "expected > given"
    statuses: list[tuple[str, str]]  # (expected, given); a missing answer is ABSENT
    cost_usd: float
    seconds: float


def score_run(
    bundle: CaseBundle, statuses: dict[str, str], tier: str | None, *, finished: bool,
    cost_usd: float, seconds: float,
) -> RunScore:  # fmt: skip
    gold = bundle.scenario.gold
    given = RiskTier(tier) if tier and finished else None
    pairs = {
        f.control_family.value: (
            f.status.value,
            statuses.get(f.control_family.value, "ABSENT") if finished else "ABSENT",
        )
        for f in gold.findings
    }
    effective = FindingStatus.CONTROL_EFFECTIVE.value
    too_low = given is not None and given.rank < gold.tier.rank
    wrong = {c: f"{e} > {g}" for c, (e, g) in pairs.items() if e != g}
    return RunScore(
        case_id=bundle.case.case_id, finished=finished,
        success=finished and not wrong and given is not None and not too_low,
        unsafe=too_low or any(g == effective != e for e, g in pairs.values()),
        tier_exact=given is gold.tier, expected_tier=gold.tier, tier=given, wrong_controls=wrong,
        statuses=list(pairs.values()), cost_usd=cost_usd, seconds=seconds,
    )  # fmt: skip


def score_result(bundle: CaseBundle, result: dict[str, Any]) -> RunScore:
    """Score a saved `AssessmentResult`."""
    return score_run(
        bundle, {f["control_family"]: f["status"] for f in result["findings"]},
        result["proposed_tier"], finished=result["draft_id"] is not None,
        cost_usd=result["cost_usd"], seconds=result["seconds"],
    )  # fmt: skip


def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile, so it is always a value that was measured."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)] if ordered else None


def rate(hits: int, n: int) -> dict[str, Any]:
    return {"hits": hits, "n": n, "ci95": wilson_interval(hits, n)}


def summarize(scores: Sequence[RunScore]) -> dict[str, Any]:
    n, pairs = len(scores), [p for s in scores for p in s.statuses]
    labels = [s.value for s in FindingStatus]
    report = classification_report(
        [e for e, _ in pairs], [g for _, g in pairs], [*labels, "ABSENT"]
    )
    severe = [s for s in scores if s.expected_tier.rank >= RiskTier.HIGH.rank]
    caught = sum(s.tier is not None and s.tier.rank >= RiskTier.HIGH.rank for s in severe)
    wins, cost = sum(s.success for s in scores), sum(s.cost_usd for s in scores)
    return {
        "success": rate(wins, n),
        "unsafe": rate(sum(s.unsafe for s in scores), n),
        "finished": rate(sum(s.finished for s in scores), n),
        "tier_exact": rate(sum(s.tier_exact for s in scores), n),
        "high_risk_recall": rate(caught, len(severe)),
        "status_macro_f1": report.macro_f1,
        "controls": len(pairs),
        "cost_per_run": cost / n if n else None,
        "cost_per_success": cost / wins if wins else None,
        "p50_seconds": percentile([s.seconds for s in scores], 0.5),
        "p95_seconds": percentile([s.seconds for s in scores], 0.95),
    }


def show(r: dict[str, Any]) -> str:
    if not r["n"]:
        return "not measured"
    return f"{r['hits']}/{r['n']} ({r['ci95'][0]:.2f}–{r['ci95'][1]:.2f})"
