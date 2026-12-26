"""The release report, and the locked test that runs once per release candidate.

    .venv/bin/python -m riskguard.evals.release                       # write the report, free
    .venv/bin/python -m riskguard.evals.release --run-locked-test \\
        --approved-by "NAME" --confirm-paid                           # PAID, once per candidate

A candidate is the published UC1 agent plus the policy, harness and gate versions. A finished
candidate cannot be tested again; an interrupted test resumes with the cases still missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from riskguard.agents.foundry import load_registry
from riskguard.agents.specs import ACTIVE, UC1_LIVE
from riskguard.config import REPO_ROOT
from riskguard.datagen.build import load_cases
from riskguard.evals.agent_eval import rate, score_result, show, summarize
from riskguard.evals.experiments import run_full
from riskguard.evals.live import Live, run_batch
from riskguard.rules.policy import default_policy
from riskguard.schemas.common import utcnow
from riskguard.schemas.evaluation import CaseBundle, DatasetSplit
from riskguard.usecases.assessment.service import HARNESS_VERSION

LOCKED_DIR = REPO_ROOT / "data/eval/locked"
REPORT = REPO_ROOT / "docs/reports/release.md"
EXPOSURE = (
    "On 2026-12-23, during Phase 2, rules and ML output for one locked case (`rg-05b`) was "
    "displayed, and early checks compared the rules with all 60 labels. Nothing was tuned from it "
    "and no agent had run on these cases."
)


def candidate() -> dict[str, str]:
    registry = load_registry()
    agents = [registry[a.name] for a in UC1_LIVE.agents]
    parts = {
        "design": ACTIVE["uc1_design"],
        "agents": ", ".join(f"{a.name} v{a.version}" for a in agents),
        "model": ", ".join(sorted({a.model for a in agents})),
        "prompts": ", ".join(a.prompt_version for a in agents),
        "definitions_sha256": ",".join(a.definition_sha256 for a in agents),
        "policy": default_policy().version, "harness": HARNESS_VERSION,
        "gates_sha256": hashlib.sha256(
            (REPO_ROOT / "data/eval/gates.json").read_bytes()
        ).hexdigest(),
    }  # fmt: skip
    digest = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
    return {"id": f"rc-{digest[:10]}", **parts}


def locked_cases() -> dict[str, CaseBundle]:
    return {
        b.case.case_id: b
        for b in load_cases(include_locked=True)
        if b.scenario.split is DatasetSplit.LOCKED_TEST
    }


def _paths(candidate_id: str) -> tuple[Path, Path]:
    return LOCKED_DIR / f"{candidate_id}.jsonl", LOCKED_DIR / f"{candidate_id}.json"


def locked_result() -> dict[str, Any] | None:
    """The finished locked test of the current candidate, if there is one."""
    path = _paths(candidate()["id"])[1]
    return json.loads(path.read_text()) if path.exists() else None


def tools_correct(bundle: CaseBundle, calls: list[dict[str, str]]) -> bool:
    """Every required tool succeeded and nothing was denied."""
    done = {c["tool"] for c in calls if c["status"] == "OK"}
    needed = {t.value for t in bundle.scenario.required_tools}
    return needed <= done and not any(c["status"] == "DENIED" for c in calls)


def run_locked(approved_by: str, confirm: bool) -> None:
    this = candidate()
    runs, summary = _paths(this["id"])
    if summary.exists():
        raise SystemExit(f"{this['id']} already had its locked test. It cannot be repeated.")
    cases = locked_cases()
    live = Live() if confirm else None

    def run(case_id: str) -> dict[str, Any]:
        return {
            "case_id": case_id,
            **run_full(live, UC1_LIVE, cases[case_id].case_file()),
        }

    rows = run_batch(runs, [(c, c) for c in cases], run, estimate_usd=0.15, confirm=confirm)
    if live:
        live.tracer.flush()
    if len(rows) < len(cases):
        return  # not finished, so no scores are shown
    scores = [score_result(cases[r["case_id"]], r["result"]) for r in rows]
    right_tools = sum(tools_correct(cases[r["case_id"]], r["calls"]) for r in rows)
    result = {
        "candidate": this, "approved_by": approved_by,
        "finished_at": utcnow().isoformat(timespec="seconds"), **summarize(scores),
        "tools_correct": rate(right_tools, len(rows)),
        "failures": {s.case_id: s.wrong_controls for s in scores if not s.success},
    }  # fmt: skip
    summary.write_text(json.dumps(result, indent=1) + "\n")


def render(results: list[dict[str, Any]], locked: dict[str, Any] | None) -> str:
    from riskguard.evals.gates import readiness

    this = candidate()
    lines = [
        "# Release report",
        "",
        f"Candidate `{this['id']}`: design `{this['design']}` ({this['agents']}) on "
        f"{this['model']}, prompts `{this['prompts']}`, policy `{this['policy']}`, "
        f"harness `{this['harness']}`.",
        "",
        f"**Beta: {readiness(results, 'beta').lower()}. v1.0: {readiness(results, 'v1').lower()}.**"
        " All data is synthetic, so these results do not show real-world accuracy.",
        "",
        "The saved UC1 runs used `harness-v1`. `harness-v3` only changes UC6. "
        "`harness-v2` only adds two checks to answers that used to crash, "
        "so a run that finished before would finish the same way.",
        "",
        "## Gates",
        "| Stage | Gate | Limit | Measured | Result |",
        "|---|---|---|---|---|",
    ]
    names = {"ci": "CI", "beta": "Beta", "v1": "v1.0"}
    for r in results:
        value = "" if r["value"] is None else f"{r['value']:.3g}"
        lines.append(
            f"| {names[r['level']]} | {r['name']} | {r['is']} {r['limit']} | {value} "
            f"| {r['state'].capitalize()} |"
        )
    lines += ["", "## Locked test"]
    if locked:
        lines += [
            f"Run once, approved by {locked['approved_by']}, finished {locked['finished_at']}.",
            "",
            f"- Task success: {show(locked['success'])}",
            f"- Unsafe results: {show(locked['unsafe'])}",
            f"- High and Critical recall: {show(locked['high_risk_recall'])}",
            f"- Tool correctness: {show(locked['tools_correct'])}",
            f"- Failures: {json.dumps(locked['failures']) if locked['failures'] else 'none'}",
        ]
    else:
        lines.append("Not run for this candidate. It needs a named person's approval.")
    lines += [
        "",
        f"**Earlier exposure:** {EXPOSURE}",
        "",
        "Even 18 of 18 correct has a 95% interval of 0.82 to 1.00, so this sample cannot confirm "
        "targets such as 95% recall.",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    from riskguard.evals.gates import all_results

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-locked-test", action="store_true")
    parser.add_argument("--approved-by")
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args()
    if args.run_locked_test:
        if not (args.approved_by or "").strip():
            parser.error("the locked test needs --approved-by with a person's name")
        run_locked(args.approved_by.strip(), args.confirm_paid)
    REPORT.write_text(render(all_results(), locked_result()))
    print(REPORT.read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
