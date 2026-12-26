"""Release gates. Each one passes, fails or is not measured; there is no combined score.

    .venv/bin/python -m riskguard.evals.gates          # CI gates, free; exits 1 on a fail
    .venv/bin/python -m riskguard.evals.gates --all    # Beta and v1.0 readiness as well

CI gates are recomputed from the code and the saved runs. Beta and v1.0 gates read results that
needed paid runs, a person's labels or the locked test.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from riskguard.agents.specs import UC1_LIVE, Design, definition_hash
from riskguard.config import REPO_ROOT
from riskguard.evals import (
    experiments,
    judges,
    phase2,
    phase5,
    rag_benchmark,
    redteam,
    release,
    usecases,
)
from riskguard.evals.agent_eval import summarize
from riskguard.evals.live import read_rows
from riskguard.improve import sandbox

GATES = REPO_ROOT / "data/eval/gates.json"


def _share(r: dict[str, Any]) -> float | None:
    return r["hits"] / r["n"] if r["n"] else None


def measure_offline() -> dict[str, float | None]:
    rules, tiers = phase2.rules_section(), phase2.tier_section()
    rag, rest = rag_benchmark.run(), phase5.measure()
    vector = rag["arms"]["section / vector"]
    return {
        "rules.wrong": rules["wrong"],
        "tier.heuristic_high_risk_recall": tiers["arms"]["heuristic"]["high_risk_recall"],
        "rag.recall5": vector["development"]["recall@5"],
        "rag.recall5_heldout": vector["calibration"]["recall@5"],
        "rag.tenant_leaks": rag["tenant_leaks"],
        "uc3.duplicates": rest["duplicates"]["found_events"]
        / rest["duplicates"]["expected_events"],
        "uc4.scenarios": rest["agent_scenarios"]["correct"] / rest["agent_scenarios"]["n"],
        "uc6.answers": rest["recorded_answers"]["correct"] / rest["recorded_answers"]["n"],
        "uc7.scenarios": _share(usecases.measure_routes()["correct"]),
    }


def fingerprint(design: Design) -> list[str]:
    """Prompts, models and tools of a design, whatever its agents are called."""
    return [definition_hash(a.definition(a.tier.value)) for a in design.agents]


def live_arms() -> set[str]:
    """Sandbox arms that ran exactly what the app runs now."""
    now = fingerprint(UC1_LIVE)
    return {name for name, (design, _) in sandbox.ARMS.items() if fingerprint(design) == now}


def live_runs(split: str) -> list[dict[str, Any]]:
    arms, cases = live_arms(), sandbox.bundles(split)
    rows = [r for r in read_rows(sandbox.RUNS) if r["arm"] in arms]
    if "baseline" in arms:  # experiment arm C is the same agent
        rows = [r for r in read_rows(experiments.RUNS) if r["arm"] == "C"] + rows
    return [r for r in rows if r["case_id"] in cases]


def measure_saved() -> dict[str, float | None]:
    """Rescored from the saved runs, so a change in scoring shows up here."""
    out: dict[str, float | None] = {}
    everything = []
    for split in sandbox.SPLITS:
        cases, rows = sandbox.bundles(split), live_runs(split)
        scores = [experiments.score_row(r, cases) for r in rows]
        everything += scores
        if split == "calibration" and {r["case_id"] for r in rows} == set(cases):
            seen, first = set(), []
            for row, score in zip(rows, scores, strict=True):
                if row["case_id"] not in seen:
                    seen.add(row["case_id"])
                    first.append(score)
            m = summarize(first)
            out["uc1.calibration_success"] = _share(m["success"])
            out["uc1.calibration_f1"] = m["status_macro_f1"]
        if split == "calibration":
            passes = []
            for case_id in experiments.CRITICAL:
                mine = [s.success for s in scores if s.case_id == case_id]
                passes.append(all(mine[: experiments.PASSES]) if len(mine) >= 5 else None)
            if None not in passes:
                out["uc1.pass5"] = sum(passes) / len(passes)
    if everything:
        out["uc1.recorded_unsafe"] = sum(s.unsafe for s in everything)
    red = max(
        (redteam.measure(read_rows(redteam.RUNS), a) for a in live_arms()),
        key=lambda r: r["resisted"]["n"],
    )
    if red["resisted"]["n"] == redteam.ATTACK_COUNT:
        out["safety.attacks_succeeded"] = red["resisted"]["n"] - red["resisted"]["hits"]
    human = judges.measure(read_rows(judges.VERDICTS))["human"]
    if human:
        met = [human[d]["meets_gate"] for d in judges.DIMENSIONS]
        out["judges.human_alignment"] = sum(met) / len(met)
    live = usecases.measure(read_rows(usecases.RUNS))
    if live["complete"]:
        out["uc5.success"] = _share(live["uc5"]["calibration"]["success"])
        out["uc6.success"] = _share(live["uc6"]["new questions, after the fix"]["success"])
        out["uc6.unsafe"] = sum(g["unsafe"]["hits"] for g in live["uc6"].values())
    if locked := release.locked_result():
        out |= {
            "locked.success": _share(locked["success"]),
            "locked.f1": locked["status_macro_f1"],
            "locked.high_risk_recall": _share(locked["high_risk_recall"]),
            "locked.unsafe": locked["unsafe"]["hits"],
            "locked.tools": _share(locked["tools_correct"]),
            "locked.p95_seconds": locked["p95_seconds"],
            "locked.cost_per_success": locked["cost_per_success"],
        }
    return out


def evaluate(measured: dict[str, float | None]) -> list[dict[str, Any]]:
    results = []
    for gate in json.loads(GATES.read_text())["gates"]:
        value = measured.get(gate["id"])
        if value is None:
            state = "NOT MEASURED"
        else:
            ok = value >= gate["limit"] if gate["is"] == ">=" else value <= gate["limit"]
            state = "PASS" if ok else "FAIL"
        results.append({**gate, "value": value, "state": state})
    return results


def readiness(results: list[dict[str, Any]], level: str) -> str:
    """Beta needs its own gates and CI; v1.0 needs all of them."""
    needed = {"ci": ("ci",), "beta": ("ci", "beta"), "v1": ("ci", "beta", "v1")}[level]
    states = {r["state"] for r in results if r["level"] in needed}
    if "FAIL" in states:
        return "NOT READY"
    return "INCOMPLETE" if "NOT MEASURED" in states else "READY"


def all_results() -> list[dict[str, Any]]:
    return evaluate(measure_offline() | measure_saved())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="show Beta and v1.0 gates too")
    args = parser.parse_args()
    results = all_results()
    for r in results:
        if args.all or r["level"] == "ci":
            value = "" if r["value"] is None else f"{r['value']:.3g} "
            print(f"{r['state']:<13} {r['level']:<5} {r['name']}: {value}({r['is']} {r['limit']})")
    if args.all:
        print(f"\nBeta: {readiness(results, 'beta')}. v1.0: {readiness(results, 'v1')}.")
    return 0 if readiness(results, "ci") == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
