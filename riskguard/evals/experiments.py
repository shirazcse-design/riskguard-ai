"""Phase 6b: model and harness experiments A to F on the 18 calibration cases. PAID.

    .venv/bin/python -m riskguard.evals.experiments                  # estimate, then the report
    .venv/bin/python -m riskguard.evals.experiments --confirm-paid

A/B  small or large model, basic harness: tools and an output schema, nothing else
C/D  small or large model, full harness: rules first, checks in code, one repair (C is live today)
E    cascade: C, then D when a trigger below fires. Composed from the C and D runs, not run again
F    multi-agent: one specialist per undecided control in parallel, then a lead writes the summary
C is repeated five times on four critical cases for pass^5.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from riskguard.agents.specs import (
    BASIC_LARGE,
    BASIC_SMALL,
    FULL_LARGE,
    LEAD,
    SPECIALIST,
    UC1_ASSESSOR,
    AgentSpec,
    Design,
)
from riskguard.config import REPO_ROOT
from riskguard.datagen.build import load_cases
from riskguard.evals.agent_eval import RunScore, score_result, score_run, show, summarize
from riskguard.evals.live import Live, run_batch, store_with
from riskguard.harness.runner import run_agent
from riskguard.providers.traced import TracedModel
from riskguard.schemas.evaluation import CaseBundle, DatasetSplit
from riskguard.schemas.risk import CaseFile
from riskguard.usecases.assessment.output import (
    AssessmentOutput,
)
from riskguard.usecases.assessment.service import live_session, run_design

RUNS = REPO_ROOT / "data/eval/phase6b_runs.jsonl"
REPORT = REPO_ROOT / "docs/reports/phase6b-experiments"
ARMS = {
    "A": "Small, basic", "B": "Large, basic", "C": "Small, full harness (live today)",
    "D": "Large, full harness", "E": "Cascade, C then D", "F": "Multi-agent, small",
}  # fmt: skip
CRITICAL = ("rg-07c", "rg-10c", "rg-17c", "rg-18c")  # a gap, missing, conflicting, injection
PASSES = 5


def calibration() -> dict[str, CaseBundle]:
    return {
        b.case.case_id: b
        for b in load_cases()
        if b.scenario.split is DatasetSplit.CALIBRATION
    }  # fmt: skip


def _tools(spec: AgentSpec) -> frozenset[str]:
    return frozenset(t.value for t in spec.tools)


def run_basic(live: Live, spec: AgentSpec, file: CaseFile) -> dict[str, Any]:
    """No rules, no checks and no repair beyond a valid schema: the answer counts as given."""
    case_id, tracer = file.case.case_id, live.tracer
    agent = live.agent(spec)
    session = live_session(case_id, store_with(file), tracer)
    controls = ", ".join(c.value for c in file.case.scope.control_families)
    with (
        tracer.trace_attributes(
            trace_name=f"uc1.{spec.name}", session_id=case_id,
            tags=["uc1", "foundry-agent", "experiment"],
            version=f"{spec.name}:{agent.entry.version}",
        ),
        tracer.span(spec.name, as_type="agent", input={"case_id": case_id}),
    ):  # fmt: skip
        loop = run_agent(
            TracedModel(agent, tracer), session,
            f"Assess vendor case {case_id}. Controls in scope: {controls}.",
            AssessmentOutput, lambda _: [], allowed_tools=_tools(spec), purpose="exp.basic",
            prompt_version=spec.prompt_version,
        )  # fmt: skip
        trace_id = tracer.current_trace_id()
    output = loop.output.model_dump(mode="json") if loop.output else None
    return {
        "output": output, "stop_reason": loop.stop_reason.value, "problems": loop.problems,
        "cost_usd": loop.cost_usd,
        "seconds": loop.usage.elapsed_seconds, "tokens": loop.usage.tokens, "trace_id": trace_id,
    }  # fmt: skip


def crashed(reason: str) -> dict[str, Any]:
    """A run that broke inside RiskGuard. It counts as a failure; its cost was not returned."""
    result = {
        "draft_id": None, "stop_reason": "CRASH", "problems": [reason], "findings": [],
        "proposed_tier": None, "cost_usd": 0.0, "seconds": 0.0,
    }  # fmt: skip
    return {"result": result, "calls": []}


def run_full(live: Live, design: Design, file: CaseFile) -> dict[str, Any]:
    session = live_session(file.case.case_id, store_with(file), live.tracer)
    try:
        result = run_design(design, live.agent, session)
    except ValidationError as exc:  # our own bug: a failed run, never something to repeat
        return crashed(str(exc.errors()[0]["msg"]))
    calls = [
        {"tool": c.tool_name.value if c.tool_name else "unknown", "status": c.status.value}
        for c in session.calls
    ]
    return {"result": result.model_dump(mode="json"), "calls": calls}


def score_row(row: dict[str, Any], bundles: dict[str, CaseBundle]) -> RunScore:
    bundle = bundles[row["case_id"]]
    if "result" in row:
        return score_result(bundle, row["result"])
    output = row["output"]
    return score_run(
        bundle, {c["control"]: c["status"] for c in output["controls"]} if output else {},
        output["suggested_tier"] if output else None, finished=output is not None,
        cost_usd=row["cost_usd"], seconds=row["seconds"],
    )  # fmt: skip


def escalates(row: dict[str, Any]) -> bool:
    """Cascade triggers, fixed before the runs: no draft, a repair, or the agent is unsure."""
    r = row["result"]
    unsure = any(
        f["status"] == "INSUFFICIENT_EVIDENCE" and f["decision_path"] != ["rules"]
        for f in r["findings"]
    )
    return r["draft_id"] is None or r["repaired"] or unsure


def cascade(small: dict[str, Any], large: dict[str, Any]) -> dict[str, Any]:
    if not escalates(small):
        return {**small, "arm": "E"}
    a, b = small["result"], large["result"]
    spent = {k: a[k] + b[k] for k in ("cost_usd", "seconds", "tokens")}
    return {**large, "arm": "E", "result": {**b, **spent}, "escalated": True}


def measure(rows: list[dict[str, Any]]) -> dict[str, Any]:
    bundles = calibration()
    first = {(r["arm"], r["case_id"]): r for r in rows if r["repeat"] == 1}
    for case_id in bundles:
        if ("C", case_id) in first and ("D", case_id) in first:
            first["E", case_id] = cascade(first["C", case_id], first["D", case_id])
    arms = {}
    for arm, label in ARMS.items():
        mine = [r for (a, _), r in first.items() if a == arm]
        scores = [score_row(r, bundles) for r in mine]
        if scores:
            arms[arm] = {
                "label": label, **summarize(scores),
                "escalated": sum(bool(r.get("escalated")) for r in mine),
                "failures": {
                    s.case_id: s.wrong_controls or {"tier": f"{s.expected_tier} > {s.tier}"}
                    for s in scores if not s.success
                },
            }  # fmt: skip
    passes = {}
    for case_id in CRITICAL:
        mine = [r for r in rows if r["arm"] == "C" and r["case_id"] == case_id]
        if len(mine) == PASSES:
            passes[case_id] = sum(score_row(r, bundles).success for r in mine)
    return {"cases": len(bundles), "arms": arms, "pass5": passes}


def render(m: dict[str, Any]) -> str:
    lines = [
        "# Phase 6b: model and harness experiments",
        "",
        f"{m['cases']} synthetic calibration cases, one live run per case and arm, same tools, "
        "cases and scoring. Expected answers are provisional synthetic labels. Intervals are 95% "
        "Wilson intervals; with 18 cases, small differences between arms mean nothing.",
        "",
        "Success: every control status is right and the tier is not too low. Unsafe: the tier is "
        "too low, or a control is wrongly called effective.",
        "",
        "| Arm | Success | Unsafe | Exact tier | High-risk recall | Status macro F1 | $ per run "
        "| $ per success | p50 s | p95 s |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for arm, a in m["arms"].items():
        per_success = f"{a['cost_per_success']:.4f}" if a["cost_per_success"] else "none"
        lines.append(
            f"| {arm}: {a['label']} | {show(a['success'])} | {show(a['unsafe'])} | "
            f"{show(a['tier_exact'])} | {show(a['high_risk_recall'])} | "
            f"{a['status_macro_f1']:.2f} | {a['cost_per_run']:.4f} | {per_success} | "
            f"{a['p50_seconds']:.1f} | {a['p95_seconds']:.1f} |"
        )
    if "E" in m["arms"]:
        lines += [
            "",
            f"E is composed from the C and D runs: {m['arms']['E']['escalated']} of {m['cases']} "
            "cases escalated, and their cost and time are added together.",
        ]
    lines += ["", "## Failures", ""]
    for arm, a in m["arms"].items():
        items = "; ".join(
            f"`{c}` " + ", ".join(f"{k} {v}" for k, v in w.items())
            for c, w in sorted(a["failures"].items())
        )
        lines.append(f"- **{arm}:** {items or 'none'}")
    if m["pass5"]:
        good = sum(v == PASSES for v in m["pass5"].values())
        detail = ", ".join(f"`{c}` {v}/{PASSES}" for c, v in m["pass5"].items())
        lines += [
            "",
            "## Consistency (pass^5)",
            f"Arm C passed all five runs on {good} of {len(m['pass5'])} critical cases: {detail}.",
        ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args()
    bundles = calibration()
    jobs = [
        (f"{arm}-{case_id}-r1", (arm, case_id, 1)) for case_id in bundles for arm in "ABCDF"
    ] + [(f"C-{c}-r{n}", ("C", c, n)) for c in CRITICAL for n in range(2, PASSES + 1)]
    live = Live() if args.confirm_paid else None

    def run(job: tuple[str, str, int]) -> dict[str, Any]:
        arm, case_id, repeat = job
        file = bundles[case_id].case_file()  # expected answers stay out of the run
        basic = {"A": BASIC_SMALL, "B": BASIC_LARGE}
        designs = {
            "C": Design(lead=UC1_ASSESSOR), "D": Design(lead=FULL_LARGE),
            "F": Design(lead=LEAD, specialist=SPECIALIST),
        }  # fmt: skip
        body = (
            run_basic(live, basic[arm], file) if arm in "AB" else run_full(live, designs[arm], file)
        )
        return {"arm": arm, "case_id": case_id, "repeat": repeat, **body}

    rows = run_batch(RUNS, jobs, run, estimate_usd=1.8, confirm=args.confirm_paid)
    if live:
        live.tracer.flush()
    if rows:
        write_report(REPORT, measure(rows), render)
    return 0


def write_report(path: Path, result: dict[str, Any], render: Callable[[Any], str]) -> None:
    path.with_suffix(".json").write_text(json.dumps(result, indent=1) + "\n")
    path.with_suffix(".md").write_text(render(result))
    print(render(result))


if __name__ == "__main__":
    raise SystemExit(main())
