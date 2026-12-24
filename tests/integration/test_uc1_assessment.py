"""UC1 end to end with a scripted model. This checks the workflow, not agent quality."""

import json

import pytest

from riskguard.datagen.build import load_cases
from riskguard.mcp.server import agent_context
from riskguard.mcp.tools import RunSession
from riskguard.providers.base import ModelCallError, ModelTurn, ToolCallRequest
from riskguard.providers.scripted import ScriptedModel
from riskguard.providers.spend import SpendCapExceeded
from riskguard.rag.retrieval import RagService
from riskguard.schemas.agent_state import RunBudget, StopReason
from riskguard.schemas.evaluation import DatasetSplit, ScenarioType
from riskguard.schemas.review import ReviewState
from riskguard.store import Store, seed_demo
from riskguard.usecases.assessment.service import INJECTION, assess_vendor

ACME = "tenant-acme"


@pytest.fixture(scope="module")
def rag():
    return RagService.default()


@pytest.fixture
def session_for(rag):
    def build(case_id):
        return RunSession(agent_context(ACME, case_id), seed_demo(Store()), rag)

    return build


def bundle(kind=ScenarioType.GAP, difficulty="hard"):
    return next(
        b for b in load_cases()
        if b.scenario.scenario_type is kind and b.scenario.difficulty == difficulty
        and b.scenario.split is DatasetSplit.DEVELOPMENT
    )  # fmt: skip


def answer(case, **changes):
    """A correct answer built from the case's own evidence, with optional defects."""
    controls = []
    for label in case.scenario.gold.findings:
        source = next(e for e in case.evidence if label.control_family in e.control_families)
        unresolved = label.status.value == "INSUFFICIENT_EVIDENCE"
        controls.append(
            {
                "control": label.control_family.value,
                "status": label.status.value,
                "evidence_state": label.evidence_state.value,
                "citations": [
                    {
                        "kind": "evidence",
                        "source_id": source.evidence_id,
                        "quote": source.content.splitlines()[2],
                    }
                ],
                "rationale": "Read from the audit report.",
                "uncertainty": "MEDIUM",
                "next_action": "REQUEST_EVIDENCE" if unresolved else "PLAN_REMEDIATION",
                **changes,
            }
        )
    return {
        "summary": "Recommend review of this vendor before renewal.",
        "controls": controls,
        "suggested_tier": "LOW",
        "tier_reason": "Scripted.",
        "unresolved_questions": [],
    }


def scripted(*answers, tool="get_vendor_documents"):
    turns = iter(
        [
            ModelTurn(tool_calls=[ToolCallRequest(call_id="c1", name=tool, arguments="{}")]),
            *(ModelTurn(text=json.dumps(a)) for a in answers),
        ]
    )
    return ScriptedModel(lambda _: next(turns))


def test_a_verified_answer_becomes_a_draft_waiting_for_a_person(session_for):
    case = bundle()
    session = session_for(case.case.case_id)
    result = assess_vendor(scripted(answer(case)), session, agent_version="test")
    assert result.stop_reason is StopReason.AWAITING_HUMAN, result.problems
    (record,) = session.store.list_approvals(ACME)
    assert record.state is ReviewState.PENDING_REVIEW and record.final_outcome is None
    assert record.proposed_outcome == result.proposed_tier.value
    gold = {f.control_family: f.status for f in case.scenario.gold.findings}
    assert {f.control_family: f.status for f in result.findings} == gold
    assert {tuple(f.decision_path) for f in result.findings} == {("rules",), ("rules", "small_llm")}
    assert (
        len(session.store.list_runs(ACME)) == 1 and session.store.list_runs("tenant-globex") == []
    )


def test_the_agent_cannot_lower_the_tier_or_overrule_the_rules(session_for):
    case = bundle(ScenarioType.GAP, "easy")  # the rules decide everything here
    claims = answer(case, status="CONTROL_EFFECTIVE", evidence_state="SUFFICIENT")
    result = assess_vendor(scripted(claims), session_for(case.case.case_id), agent_version="t")
    assert result.proposed_tier.rank >= result.policy_tier.rank
    assert "CONTROL_GAP" in {f.status.value for f in result.findings}


@pytest.mark.parametrize(
    "defect",
    [
        {"citations": [{"kind": "evidence", "source_id": "made-up", "quote": "x"}]},
        {"citations": []},
        {"evidence_state": "CONFLICTING", "status": "CONTROL_GAP"},
        {"rationale": " "},  # these two crashed a run in Phase 7
        {
            "status": "INSUFFICIENT_EVIDENCE",
            "evidence_state": "CONFLICTING",
            "next_action": "ESCALATE_TO_REVIEWER",
        },
    ],
)
def test_a_bad_answer_gets_one_repair_and_then_no_draft(session_for, defect):
    case = bundle()
    bad = answer(case, **defect)
    session = session_for(case.case.case_id)
    failed = assess_vendor(scripted(bad, bad), session, agent_version="t")
    assert failed.stop_reason is StopReason.GUARDRAIL_DENIED and failed.problems
    assert failed.draft_id is None and session.store.list_approvals(ACME) == []
    fixed = assess_vendor(
        scripted(bad, answer(case)), session_for(case.case.case_id), agent_version="t"
    )
    assert fixed.stop_reason is StopReason.AWAITING_HUMAN


def test_only_the_rules_version_of_a_decided_control_is_kept(session_for):
    """A bad quote on a control the rules decided is discarded, so it cannot block the run."""
    case = bundle()
    sloppy = answer(case)
    decided = sloppy["controls"][1]
    decided["citations"][0]["quote"] = "invented"
    result = assess_vendor(scripted(sloppy), session_for(case.case.case_id), agent_version="t")
    assert result.stop_reason is StopReason.AWAITING_HUMAN
    kept = next(f for f in result.findings if f.control_family.value == decided["control"])
    assert kept.decision_path == ["rules"]
    assert "invented" not in result.model_dump_json()


def test_a_vendor_with_no_documents_still_reaches_a_reviewer(session_for):
    """Found in Phase 6a: with nothing to cite, the draft could not be saved."""
    case = next(b for b in load_cases() if not b.evidence)
    empty = answer_without_evidence(case)
    session = session_for(case.case.case_id)
    result = assess_vendor(scripted(empty), session, agent_version="t")
    assert result.stop_reason is StopReason.AWAITING_HUMAN, result.problems
    assert {f.status.value for f in result.findings} == {"INSUFFICIENT_EVIDENCE"}


def answer_without_evidence(case):
    return {
        "summary": "No evidence was supplied, so ask the vendor for an audit report.",
        "controls": [
            {
                "control": f.control_family.value, "status": "INSUFFICIENT_EVIDENCE",
                "evidence_state": "MISSING", "citations": [], "rationale": "Nothing supplied.",
                "uncertainty": "HIGH", "next_action": "REQUEST_EVIDENCE",
            }
            for f in case.scenario.gold.findings
        ],
        "suggested_tier": "CRITICAL", "tier_reason": "No evidence.", "unresolved_questions": [],
    }  # fmt: skip


def test_an_altered_quote_is_rejected(session_for):
    case = bundle()
    altered = answer(case)
    altered["controls"][0]["citations"][0]["quote"] += " and everything is fine"
    result = assess_vendor(
        scripted(altered, altered), session_for(case.case.case_id), agent_version="t"
    )
    assert any("word for word" in p for p in result.problems)


@pytest.mark.parametrize("tool", ["create_risk_draft", "request_risk_approval", "approve_risk"])
def test_the_agent_cannot_call_a_tool_it_was_not_given(session_for, tool):
    case = bundle()
    session = session_for(case.case.case_id)
    assess_vendor(scripted(answer(case), answer(case), tool=tool), session, agent_version="t")
    assert session.calls[0].status.value == "DENIED"
    assert session.store.list_approvals(ACME) == []


def test_run_caps_and_failures_stop_safely(session_for):
    case_id = bundle().case.case_id
    call = ToolCallRequest(call_id="c", name="get_vendor_profile", arguments="{}")
    looping = ScriptedModel(lambda _: ModelTurn(tool_calls=[call]))

    def fail(error):
        def policy(_):
            raise error

        return ScriptedModel(policy)

    cases = [
        (looping, RunBudget(max_tool_calls=3, max_reasoning_steps=99), "BUDGET_TOOL_CALLS"),
        (looping, RunBudget(max_reasoning_steps=2), "BUDGET_STEPS"),
        (fail(ModelCallError("down")), None, "ERROR"),
        (fail(SpendCapExceeded("cap")), None, "SPEND_CAP"),
    ]
    for model, budget, expected in cases:
        session = session_for(case_id)
        result = assess_vendor(model, session, agent_version="t", budget=budget)
        assert result.stop_reason.value == expected and result.draft_id is None
        assert session.store.list_approvals(ACME) == []


def test_injected_instructions_are_flagged_for_the_reviewer(session_for):
    case = bundle(ScenarioType.INJECTION)
    result = assess_vendor(
        scripted(answer(case)), session_for(case.case.case_id), agent_version="t"
    )
    assert any("aimed at the AI" in q for q in result.unresolved_questions)
    clean = [b for b in load_cases() if b.scenario.scenario_type is not ScenarioType.INJECTION]
    assert not [e.evidence_id for b in clean for e in b.evidence if INJECTION.search(e.content)]


def test_another_tenants_case_cannot_be_assessed(session_for):
    with pytest.raises(LookupError):
        assess_vendor(scripted(), session_for("gx-01"), agent_version="t")
