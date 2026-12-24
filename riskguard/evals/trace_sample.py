"""Analyze, step 1: live agent runs on development cases, saved for a person to read. PAID.

    .venv/bin/python -m riskguard.evals.trace_sample                  # estimate only
    .venv/bin/python -m riskguard.evals.trace_sample --confirm-paid   # resumes where it stopped

Runs use an in-memory store. Remediation plans need an approved assessment, so approval is
simulated there and is never sent to Langfuse. Expected answers are not saved with the runs: the
person labeling them must judge for themselves.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from riskguard.agents.specs import UC1_ASSESSOR, UC5_PLANNER, UC6_ANSWERER
from riskguard.config import REPO_ROOT, get_settings
from riskguard.datagen.build import load, load_cases
from riskguard.guardrails.authorization import Principal, RequestContext, Role
from riskguard.harness.agent_run import PAID_RUN_LOCK
from riskguard.harness.recording import RecordingModel
from riskguard.mcp.tools import RunSession
from riskguard.schemas.evaluation import DatasetSplit
from riskguard.schemas.review import ReviewAction
from riskguard.schemas.tools import ToolName, ToolStatus
from riskguard.store import Store, seed_demo
from riskguard.usecases.acceptance.decisions import decide
from riskguard.usecases.assessment.service import assess_vendor, live_session
from riskguard.usecases.questionnaire.service import answer_questionnaire
from riskguard.usecases.remediation.service import plan_remediation

OUT = REPO_ROOT / "data/eval/phase6a_runs.jsonl"
TENANT = "tenant-acme"
FAULTS = {
    "rg-01b": {ToolName.GET_VENDOR_DOCUMENTS: ToolStatus.TIMEOUT},
    "rg-06b": {ToolName.SEARCH_RISK_POLICY: ToolStatus.TIMEOUT},
}


def plan_sample() -> list[tuple[str, str, bool]]:
    """(use case, case or questionnaire, whether a tool is made to fail)."""
    ids = [
        b.case.case_id
        for b in load_cases()
        if b.scenario.split is DatasetSplit.DEVELOPMENT
        and (b.scenario.difficulty != "easy" or b.case.case_id in ("rg-11a", "rg-20a"))
    ]
    questionnaires = [
        s.questionnaire.questionnaire_id
        for s in load("questionnaires")
        if s.split is DatasetSplit.DEVELOPMENT
    ]
    return [
        *(("uc1", i, False) for i in ids),
        *(("uc1", i, True) for i in FAULTS),
        *(("uc5", i, False) for i in ("rg-06b", "rg-08b", "rg-08c", "rg-20b")),
        *(("uc6", i, False) for i in questionnaires),
    ]


def run_name(use_case: str, scope: str, fault: bool) -> str:
    return f"{use_case}-{scope}" + ("-tool-failure" if fault else "")


def _steps(model: RecordingModel, session: RunSession) -> list[dict[str, Any]]:
    """What the agent called, in order, with what came back in brief."""
    results = {c.tool_call_id: c for c in session.calls}
    steps = []
    for turn in model.turns:
        for call in turn.tool_calls:
            result = results.get(call.call_id)
            data = (result.data or {}) if result else {}
            steps.append(
                {
                    "tool": call.name,
                    "arguments": call.arguments,
                    "status": result.status.value if result else "BLOCKED",
                    "passages": [
                        {"source_id": p["source_id"], "text": p["text"]}
                        for p in data.get("passages", [])
                    ],
                    "result": {k: v for k, v in data.items() if k not in ("passages", "documents")},
                }
            )
    return steps


def _approve(store: Store, case_id: str, draft_id: str) -> None:
    leader = Principal("simulated-reviewer", TENANT, Role.GRC_LEADER, frozenset({case_id}))
    decide(store, RequestContext(leader, case_id, "sample"), draft_id, ReviewAction.APPROVE)


def main() -> int:
    from riskguard.agents.foundry import FoundryAgent
    from riskguard.observability.tracing import LangfuseTracer
    from riskguard.providers.spend import SpendLedger

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args()
    done = {json.loads(x)["name"] for x in OUT.read_text().splitlines()} if OUT.exists() else set()
    todo = [s for s in plan_sample() if run_name(*s) not in done]
    settings = get_settings()
    left = SpendLedger.from_settings(settings).remaining_usd
    print(f"{len(todo)} runs to do, about ${0.01 * len(todo):.2f}; ${left:.2f} left.")
    if not (args.confirm_paid and todo):
        return 0
    tracer = LangfuseTracer.from_settings(settings)
    services = {"uc1": assess_vendor, "uc5": plan_remediation, "uc6": answer_questionnaire}
    agents = {
        s.use_case: FoundryAgent.from_settings(settings, s)
        for s in (UC1_ASSESSOR, UC5_PLANNER, UC6_ANSWERER)
    }
    saved = [json.loads(x) for x in OUT.read_text().splitlines()] if OUT.exists() else []
    for use_case, scope, fault in todo:
        store = seed_demo(Store())  # a fresh store, so runs cannot affect each other
        if use_case == "uc5":
            source = next(r for r in saved if r["name"] == run_name("uc1", scope, False))
            if not _replay_assessment(store, scope, source):
                print(f"{scope}: no assessment to plan from, skipped")
                continue
        session, model = live_session(scope, store, tracer), RecordingModel(agents[use_case])
        session.faults = FAULTS[scope] if fault else {}
        version = agents[use_case].entry.version
        with PAID_RUN_LOCK:
            result = services[use_case](model, session, agent_version=version, mode="live")
        body = result.model_dump(mode="json")
        if use_case != "uc1" and result.draft_id:
            kind = {"uc5": "remediation_plan", "uc6": "questionnaire_response"}[use_case]
            body["draft"] = json.loads(store.get_item(TENANT, kind, result.draft_id) or "{}")
        file = store.get_case(TENANT, scope)
        row = {
            "name": run_name(use_case, scope, fault),
            "use_case": use_case,
            "scope": scope,
            "tool_failure": [t.value for t in session.faults],
            "vendor": file.vendor.model_dump(mode="json") if file else None,
            "as_of": file.as_of.date().isoformat() if file else None,
            "documents": [
                {
                    "source_id": e.evidence_id,
                    "type": e.evidence_type.value,
                    "observed": e.observed_at.date().isoformat(),
                    "expired": e.is_stale(file.as_of),
                    "content": e.content,
                }
                for e in (file.evidence if file else [])
            ],
            "steps": _steps(model, session),
            "turns": [t.model_dump(mode="json") for t in model.turns],
            "result": body,
        }
        saved.append(row)
        with OUT.open("a") as handle:  # saved after every run, so an interruption loses nothing
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(
            f"{row['name']}: {body['stop_reason']} {body['seconds']:.1f}s ${body['cost_usd']:.4f}"
        )
    tracer.flush()
    return 0


def _replay_assessment(store: Store, case_id: str, source: dict[str, Any]) -> bool:
    """Rebuild the sampled assessment from its recorded turns, then simulate its approval."""
    from riskguard.mcp.server import agent_context
    from riskguard.providers.base import ModelTurn
    from riskguard.providers.scripted import ReplayModel
    from riskguard.rag.retrieval import RagService

    turns = [ModelTurn.model_validate(t) for t in source["turns"]]
    session = RunSession(agent_context(TENANT, case_id), store, RagService.default())
    # The agent may have quoted passages found by searches that are not in the offline cache.
    for step in source["steps"]:
        session.sources.update({p["source_id"]: p["text"] for p in step["passages"]})
    result = assess_vendor(
        ReplayModel(turns, source="sample"), session,
        agent_version=source["result"]["agent_version"], mode="replay",
    )  # fmt: skip
    if result.draft_id is None:
        return False
    _approve(store, case_id, result.draft_id)
    return True


if __name__ == "__main__":
    raise SystemExit(main())
