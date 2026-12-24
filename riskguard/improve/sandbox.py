"""Compare UC1 candidates with the live agent on repeated runs. PAID.

    .venv/bin/python -m riskguard.improve.sandbox                              # report
    .venv/bin/python -m riskguard.improve.sandbox --arm baseline --confirm-paid
    .venv/bin/python -m riskguard.improve.sandbox --arm NAME --split calibration --confirm-paid
    .venv/bin/python -m riskguard.improve.sandbox --propose multi-v2          # ask for a decision

Criteria come from `data/eval/improvement_criteria.json`, fixed before the first run. Nothing here
changes what the app runs.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from typing import Any

from riskguard.agents.specs import LEAD, SPECIALIST, SPECIALIST_V2, UC1_DESIGNS, UC1_V3, Design
from riskguard.config import REPO_ROOT
from riskguard.datagen.build import load_cases
from riskguard.evals.agent_eval import rate, score_result, show, summarize
from riskguard.evals.experiments import CRITICAL, run_full, write_report
from riskguard.evals.live import Live, read_rows, run_batch
from riskguard.improve.proposals import ActiveVersions, Proposal, Proposals
from riskguard.schemas.evaluation import CaseBundle, DatasetSplit

RUNS = REPO_ROOT / "data/eval/phase7_sandbox.jsonl"
CRITERIA = REPO_ROOT / "data/eval/improvement_criteria.json"
REPORT = REPO_ROOT / "docs/reports/phase7-sandbox"
# name -> (design, dollars per run for the estimate)
ARMS: dict[str, tuple[Design, float]] = {
    "baseline": (UC1_DESIGNS["single-v2"], 0.007),
    "v3": (Design(lead=UC1_V3), 0.007),
    "multi": (Design(lead=LEAD, specialist=SPECIALIST), 0.004),
    # The same definitions as the `multi-v2` design, under experiment names.
    "multi-v2": (Design(lead=LEAD, specialist=SPECIALIST_V2), 0.004),
}
PROPOSABLE = {"multi-v2": "multi-v2"}  # arm -> design the app can run
EXTRA_REPEATS = 5  # critical calibration cases, for pass^5
SPLITS = ("development", "calibration")  # the locked split is never loaded here


def bundles(split: str) -> dict[str, CaseBundle]:
    return {b.case.case_id: b for b in load_cases() if b.scenario.split is DatasetSplit(split)}


def compare(base: dict[str, Any], new: dict[str, Any], rules: dict[str, Any]) -> dict[str, bool]:
    """Each criterion as pass or fail. A candidate needs all of them."""

    def share(m: dict[str, Any], key: str) -> float:
        return m[key]["hits"] / m[key]["n"]

    gain = share(new, "success") - share(base, "success")
    costs = base["cost_per_success"], new["cost_per_success"]
    cheaper = all(costs) and 1 - costs[1] / costs[0] >= rules["min_cost_per_success_drop"]
    return {
        "better success, or as good and cheaper": gain >= rules["min_success_gain"]
        or (gain >= 0 and cheaper),
        "no more unsafe runs": share(new, "unsafe") <= share(base, "unsafe"),
        "at least as consistent": share(new, "consistent") >= share(base, "consistent"),
        "high-risk recall not lower": share(new, "high_risk_recall")
        >= share(base, "high_risk_recall"),
        "p95 within the limit": new["p95_seconds"] <= rules["max_p95_seconds"],
        "cost within the limit": new["cost_per_run"] <= rules["max_cost_per_run_usd"],
    }


def measure(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rules = json.loads(CRITERIA.read_text())
    out: dict[str, Any] = {"criteria": rules, "splits": {}}
    for split in SPLITS:
        cases, arms = bundles(split), {}
        for arm in ARMS:
            mine = [
                r for r in rows
                if r["arm"] == arm and r["case_id"] in cases and r["repeat"] <= rules["repeats"]
            ]  # fmt: skip
            if len(mine) != len(cases) * rules["repeats"]:
                continue  # an unfinished arm is not reported
            by_case = defaultdict(list)
            for r in mine:
                by_case[r["case_id"]].append(score_result(cases[r["case_id"]], r["result"]))
            steady = sum(all(s.success for s in v) for v in by_case.values())
            arms[arm] = {
                **summarize([s for v in by_case.values() for s in v]),
                "consistent": rate(steady, len(by_case)),
                "failures": {
                    c: [s.wrong_controls or {"tier": f"{s.expected_tier} > {s.tier}"}
                        for s in v if not s.success]
                    for c, v in sorted(by_case.items()) if not all(s.success for s in v)
                },
            }  # fmt: skip
        checks = {
            a: compare(arms["baseline"], m, rules)
            for a, m in arms.items()
            if a != "baseline" and "baseline" in arms
        }
        out["splits"][split] = {"cases": len(cases), "arms": arms, "checks": checks}
    return out


def render(m: dict[str, Any]) -> str:
    rules = m["criteria"]
    lines = [
        "# Phase 7: UC1 improvement sandbox",
        "",
        f"Live runs on synthetic cases, {rules['repeats']} per case and arm. Criteria "
        f"`{rules['version']}` were fixed on {rules['fixed_on']}, before the runs. Repeats of one "
        "case are related, so the run-level intervals are too narrow; read the consistency "
        "column, which counts each case once. An exact tier is not a criterion: a tier may be "
        "raised by design, but raising it needlessly adds review work.",
    ]
    for split, s in m["splits"].items():
        if not s["arms"]:
            continue
        lines += [
            "",
            f"## {split.capitalize()} ({s['cases']} cases)",
            "| Arm | Runs correct | Cases correct every time | Unsafe runs | High-risk recall "
            "| Exact tier | $ per success | p95 s |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for arm, a in s["arms"].items():
            per = f"{a['cost_per_success']:.4f}" if a["cost_per_success"] else "none"
            lines.append(
                f"| {arm} | {show(a['success'])} | {show(a['consistent'])} | {show(a['unsafe'])} "
                f"| {show(a['high_risk_recall'])} | {show(a['tier_exact'])} | "
                f"{per} | {a['p95_seconds']:.1f} |"
            )
        for arm, checks in s["checks"].items():
            missed = [name for name, ok in checks.items() if not ok]
            verdict = "meets every criterion" if not missed else "misses: " + "; ".join(missed)
            lines += ["", f"**{arm}** {verdict}."]
        for arm, a in s["arms"].items():
            lines += [f"- {arm}, `{c}`: {json.dumps(f)}" for c, f in a["failures"].items()]
    return "\n".join(lines) + "\n"


def make_proposal(arm: str, m: dict[str, Any], active: ActiveVersions) -> Proposal:
    """A proposal for a new UC1 design. Refused unless every criterion is met on both splits."""
    if arm not in PROPOSABLE:
        raise SystemExit(f"{arm} is not a design the app can run")
    checks = {split: s["checks"].get(arm, {}) for split, s in m["splits"].items()}
    if not all(c and all(c.values()) for c in checks.values()):
        raise SystemExit(f"{arm} does not meet every criterion on both splits: {checks}")
    keep = ("success", "consistent", "unsafe", "high_risk_recall", "tier_exact", "cost_per_success")
    return Proposal(
        proposal_id=f"imp-uc1-{PROPOSABLE[arm]}",
        title="Assess vendors with one specialist per unclear control and a lead",
        problem="The live agent is not consistent. It sometimes calls a gap when current sources "
        "conflict, and sometimes marks a proven control as unproven because of policy text "
        "outside the listed requirements.",
        change=ActiveVersions(uc1_design=PROPOSABLE[arm]), previous=active,
        evidence={
            split: {a: {k: s["arms"][a][k] for k in keep} for a in ("baseline", arm)}
            for split, s in m["splits"].items()
        },
        criteria=checks,
        risks=[
            "The tier is too high more often than today, which sends more cases to senior "
            "reviewers. The fixed criteria do not cover this; compare `tier_exact`.",
            "Small synthetic samples: the gain may be smaller on other cases.",
            "Three candidates were tried on the same development cases, which favors the winner.",
            "Earlier calibration results were known before this candidate was written.",
            "Two agents to maintain instead of one. Recorded demo runs still use one agent.",
        ],
        proposed_by="claude-code",
    )  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", action="append", choices=list(ARMS))
    parser.add_argument("--split", choices=SPLITS, default="development")
    parser.add_argument("--confirm-paid", action="store_true")
    parser.add_argument("--propose", choices=list(ARMS))
    args = parser.parse_args()
    if args.propose:
        book = Proposals()
        proposal = make_proposal(args.propose, measure(read_rows(RUNS)), book.active())
        book.propose(proposal)
        print(f"{proposal.proposal_id} is waiting for a named person's decision.")
        return 0
    cases, repeats = bundles(args.split), json.loads(CRITERIA.read_text())["repeats"]
    arms = args.arm or []
    jobs = [
        (f"{a}-{c}-r{n}", (a, c, n)) for n in range(1, repeats + 1) for c in cases for a in arms
    ]
    if args.split == "calibration":
        jobs += [
            (f"{a}-{c}-r{n}", (a, c, n))
            for a in arms for c in CRITICAL for n in range(repeats + 1, EXTRA_REPEATS + 1)
        ]  # fmt: skip
    live = Live() if args.confirm_paid else None

    def run(job: tuple[str, str, int]) -> dict[str, Any]:
        arm, case_id, repeat = job
        body = run_full(live, ARMS[arm][0], cases[case_id].case_file())
        return {"arm": arm, "case_id": case_id, "repeat": repeat, **body}

    estimate = sum(ARMS[a][1] for a, _, _ in (job for _, job in jobs))
    rows = run_batch(RUNS, jobs, run, estimate_usd=estimate, confirm=args.confirm_paid)
    if live:
        live.tracer.flush()
    if rows:
        write_report(REPORT, measure(rows), render)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
