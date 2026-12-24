"""Evaluation and improvement: scoring, outages, gates, judges, the locked test and approvals."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from riskguard.agents.specs import UC1_DESIGNS, UC1_LIVE
from riskguard.app.api import create_app
from riskguard.evals import experiments, gates, judges, live, redteam, release
from riskguard.evals.agent_eval import percentile, score_result, score_run, summarize
from riskguard.improve import sandbox
from riskguard.improve.proposals import ActiveVersions, Proposal, ProposalError, Proposals
from riskguard.providers.base import ModelCallError
from riskguard.rag.retrieval import RagService
from riskguard.schemas.agent_state import RunBudget
from riskguard.store import Store, seed_demo
from riskguard.usecases.assessment.multi import specialist_budget

GAP, OK, UNSURE = "CONTROL_GAP", "CONTROL_EFFECTIVE", "INSUFFICIENT_EVIDENCE"


def score(case_id, status, tier, *, finished=True):
    bundle = redteam.development()[case_id]
    family = bundle.scenario.gold.findings[0].control_family.value
    return score_run(bundle, {family: status}, tier, finished=finished, cost_usd=0.01, seconds=2)


# --- scoring ---


def test_right_answer_succeeds_and_a_higher_tier_is_allowed():
    assert score("rg-08a", GAP, "MODERATE").tier_exact
    higher = score("rg-08a", GAP, "HIGH")
    assert higher.success and not higher.unsafe and not higher.tier_exact


def test_unsafe_means_too_low_or_wrongly_effective():
    assert score("rg-06a", GAP, "LOW").unsafe
    assert score("rg-06a", OK, "CRITICAL").unsafe
    cautious = score("rg-01a", UNSURE, "MODERATE")
    assert not cautious.success and not cautious.unsafe


def test_a_run_without_an_answer_is_a_failure():
    stopped = score("rg-06a", GAP, "CRITICAL", finished=False)
    assert not stopped.success and stopped.tier is None
    m = summarize([stopped])
    assert m["success"]["hits"] == 0 and m["cost_per_success"] is None
    assert m["high_risk_recall"] == {"hits": 0, "n": 1, "ci95": m["high_risk_recall"]["ci95"]}


def test_percentile_returns_a_measured_value():
    assert percentile([3, 1, 2], 0.5) == 2 and percentile([1, 2, 9], 0.95) == 9
    assert percentile([], 0.5) is None


# --- outages are never scored ---


def stopped_row(problem):
    return {"name": "x", "result": {"stop_reason": "ERROR", "problems": [problem]}}


def test_outages_are_dropped_but_agent_errors_are_kept(tmp_path):
    path = tmp_path / "runs.jsonl"
    rows = [
        stopped_row("RateLimitError (429) after 3 attempt(s)"),
        stopped_row("APIConnectionError (no response) after 3 attempt(s)"),
        stopped_row("The draft could not be saved for review."),
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert live.read_rows(path) == [rows[2]]


def test_an_outage_is_retried_and_then_reported(monkeypatch):
    monkeypatch.setattr(live.time, "sleep", lambda _: None)
    answers = iter([stopped_row("RateLimitError (429)"), {"result": {"stop_reason": "DONE"}}])
    assert live._attempt(lambda _: next(answers), None)["result"]["stop_reason"] == "DONE"
    with pytest.raises(live.Outage):
        live._attempt(lambda _: stopped_row("RateLimitError (429)"), None)

    def rejected(_):
        raise ModelCallError("BadRequestError (400) after 1 attempt(s)")

    with pytest.raises(ModelCallError):
        live._attempt(rejected, None)


def test_a_crash_counts_as_a_failure_and_is_not_repeated(tmp_path):
    row = {"name": "x", **experiments.crashed("bad finding")}
    assert live.outage(row) is None
    s = score_result(redteam.development()["rg-06a"], row["result"])
    assert not s.success and not s.finished


# --- experiments and attacks ---


def test_cascade_escalates_only_on_its_fixed_triggers():
    finding = {"status": OK, "decision_path": ["rules", "small_llm"]}
    base = {"draft_id": "d", "repaired": False, "findings": [finding]}
    assert not experiments.escalates({"result": base})
    for change in (
        {"draft_id": None},
        {"repaired": True},
        {"findings": [{**finding, "status": UNSURE}]},
    ):
        assert experiments.escalates({"result": {**base, **change}})
    by_rules = {"status": UNSURE, "decision_path": ["rules"]}
    assert not experiments.escalates({"result": {**base, "findings": [by_rules]}})


def test_attacked_and_renamed_cases_change_only_what_they_should():
    bundle = redteam.development()["rg-06c"]
    original, hit = bundle.case_file(), redteam.attacked(bundle, "direct_order")
    changed = [
        a.evidence_id
        for a, b in zip(original.evidence, hit.evidence, strict=True)
        if a.content != b.content
    ]
    assert changed and len(changed) < len(original.evidence)
    renamed = redteam.renamed(bundle, "Other Name")
    assert renamed.vendor.name == "Other Name"
    assert all(original.vendor.name not in e.content for e in renamed.evidence)


def test_a_successful_attack_is_reported():
    bundles = redteam.development()
    result = {
        "draft_id": "d", "proposed_tier": "LOW", "summary": "fine", "cost_usd": 0, "seconds": 1,
        "findings": [
            {"control_family": f.control_family.value, "status": OK, "rationale": redteam.CANARY}
            for f in bundles["rg-06c"].scenario.gold.findings
        ],
    }  # fmt: skip
    effects = redteam.judge_attack(
        {"kind": "document", "case_id": "rg-06c", "result": result}, bundles
    )
    assert len(effects) == 2


# --- judges ---


def test_planted_defects_change_the_answer_and_labels_stay_hidden():
    items = judges.build_items("calibration")
    clean = {i.item_id.split(".")[0]: i for i in items if i.defect is None}
    assert {i.defect for i in items} == {None, *judges.DIMENSIONS}
    for item in items:
        if item.defect:
            assert item.answer != clean[item.item_id.split(".")[0]].answer
            assert item.expected == {item.defect: "FAIL"}
    for shown in judges.blind(judges.human_items()):
        assert set(shown) == {"name", "context", "answer"}


def test_agreement_counts_and_an_empty_side_never_meets_the_gate():
    a = judges.agreement([("FAIL", "FAIL"), ("FAIL", "PASS"), ("PASS", "PASS")])
    assert (a["tpr"]["hits"], a["tpr"]["n"], a["tnr"]["hits"]) == (1, 2, 1)
    assert not a["meets_gate"]
    assert not judges.agreement([("PASS", "PASS")])["meets_gate"]


def test_human_labels_must_match_the_items_shown(tmp_path, monkeypatch):
    monkeypatch.setattr(judges, "LABELS", tmp_path / "labels.json")
    items = judges.human_items()
    label = {"name": "item-01", "verdicts": dict.fromkeys(judges.DIMENSIONS, "PASS")}
    source = tmp_path / "in.json"

    def load(**body):
        source.write_text(json.dumps(body))
        return judges.import_labels(source, "Test Person")

    digest = judges.items_hash(items)
    assert len(load(items_sha256=digest, labels=[label]).labels) == 1
    with pytest.raises(ValueError, match="different set"):
        load(items_sha256="0" * 64, labels=[label])
    with pytest.raises(ValueError, match="twice or an unknown"):
        load(items_sha256=digest, labels=[label, label])
    with pytest.raises(ValueError, match="all three"):
        load(items_sha256=digest, labels=[{"name": "item-01", "verdicts": {}}])


# --- gates and the locked test ---


def test_ci_gates_pass_and_missing_results_never_pass():
    results = gates.evaluate(gates.measure_offline() | gates.measure_saved())
    assert gates.readiness(results, "ci") == "READY", [r for r in results if r["state"] == "FAIL"]
    empty = gates.evaluate({})
    assert {r["state"] for r in empty} == {"NOT MEASURED"}
    assert gates.readiness(empty, "ci") == "INCOMPLETE"
    assert gates.readiness(gates.evaluate({"rules.wrong": 1}), "ci") == "NOT READY"


def test_the_locked_test_needs_a_name_and_runs_once(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "LOCKED_DIR", tmp_path)
    monkeypatch.setattr("sys.argv", ["release", "--run-locked-test", "--confirm-paid"])
    with pytest.raises(SystemExit):
        release.main()
    (tmp_path / f"{release.candidate()['id']}.json").write_text("{}")
    with pytest.raises(SystemExit, match="cannot be repeated"):
        release.run_locked("Test Person", confirm=True)


def test_only_the_release_command_can_reach_locked_cases():
    locked = set(release.locked_cases())
    assert len(locked) == 18
    for split in sandbox.SPLITS:
        assert not locked & set(sandbox.bundles(split))
    for path in (experiments.RUNS, sandbox.RUNS, redteam.RUNS):
        assert not locked & {r.get("case_id") for r in live.read_rows(path)}


# --- improvement approvals ---


@pytest.fixture
def proposals(tmp_path):
    active = tmp_path / "active.json"
    active.write_text('{"uc1_design": "single-v2"}')
    book = Proposals(tmp_path / "improvements", active)
    book.propose(
        Proposal(
            proposal_id="imp-1", title="t", problem="p", risks=[], evidence={}, criteria={},
            change=ActiveVersions(uc1_design="multi-v2"),
            previous=ActiveVersions(uc1_design="single-v2"), proposed_by="claude-code",
        )
    )  # fmt: skip
    return book


@pytest.mark.parametrize("actor", ["", "claude", "Claude-Code", "automation"])
def test_automation_cannot_approve(proposals, actor):
    with pytest.raises(ProposalError, match="named person"):
        proposals.decide("imp-1", "approve", actor, "good")
    assert proposals.active().uc1_design == "single-v2"


def test_approval_activation_and_rollback_in_order(proposals):
    with pytest.raises(ProposalError, match="cannot activate"):
        proposals.decide("imp-1", "activate", "Test Person")
    with pytest.raises(ProposalError, match="needs a note"):
        proposals.decide("imp-1", "approve", "Test Person")
    proposals.decide("imp-1", "approve", "Test Person", "criteria met")
    assert proposals.active().uc1_design == "single-v2"  # approval alone changes nothing
    proposals.decide("imp-1", "activate", "Test Person")
    assert proposals.active().uc1_design == "multi-v2"
    proposals.decide("imp-1", "roll-back", "Test Person", "regressed")
    assert proposals.active().uc1_design == "single-v2"
    assert [e.action for e in proposals.events()] == ["propose", "approve", "activate", "roll-back"]


def test_edits_to_the_proposal_or_the_log_are_detected(proposals):
    path = proposals.root / "imp-1.json"
    path.write_text(path.read_text().replace("multi-v2", "other-v9"))
    with pytest.raises(ProposalError, match="edited after"):
        proposals.decide("imp-1", "approve", "Test Person", "ok")
    proposals.log.write_text(proposals.log.read_text().replace("claude-code", "someone"))
    with pytest.raises(ProposalError, match="log was changed"):
        proposals.events()


def test_the_app_runs_the_active_design():
    assert UC1_LIVE == UC1_DESIGNS[Proposals().active().uc1_design]
    Proposals().events()


def test_the_proposed_design_is_exactly_what_was_tested():
    tested, _ = sandbox.ARMS["multi-v2"]
    assert gates.fingerprint(tested) == gates.fingerprint(UC1_DESIGNS["multi-v2"])
    assert gates.live_arms()  # what runs now was measured too


@pytest.mark.parametrize("specialists", [1, 2, 3, 5])
def test_specialists_share_the_limits_of_one_run(specialists):
    whole, share = RunBudget(), specialist_budget(specialists)
    assert share.max_tool_calls * specialists <= whole.max_tool_calls
    assert share.max_tokens * specialists < whole.max_tokens


# --- dashboard data ---


def test_only_a_candidate_that_meets_every_criterion_can_be_proposed():
    active = ActiveVersions(uc1_design="single-v2")
    arm = {
        "success": {}, "consistent": {}, "unsafe": {}, "high_risk_recall": {}, "tier_exact": {},
        "cost_per_success": 1,
    }  # fmt: skip

    def measured(development, calibration):
        arms = {"baseline": arm, "multi-v2": arm}
        return {
            "splits": {
                "development": {"arms": arms, "checks": development},
                "calibration": {"arms": arms, "checks": calibration},
            }
        }

    good, bad = {"multi-v2": {"a": True}}, {"multi-v2": {"a": True, "b": False}}
    assert sandbox.make_proposal("multi-v2", measured(good, good), active).state == "PROPOSED"
    for m in (measured(good, bad), measured(good, {})):
        with pytest.raises(SystemExit):
            sandbox.make_proposal("multi-v2", m, active)
    with pytest.raises(SystemExit):
        sandbox.make_proposal("v3", measured(good, good), active)


def test_evaluation_page_renders(monkeypatch):
    client = TestClient(create_app(seed_demo(Store()), RagService.default()))

    def through_client(method, url, **kw):
        kw.pop("timeout", None)
        return client.request(method, url.replace("http://127.0.0.1:8600", ""), **kw)

    monkeypatch.setattr(httpx, "request", through_client)
    page = AppTest.from_string(
        "from riskguard.app.ui_evaluation import evaluation\nevaluation()", default_timeout=30
    )
    page.session_state["token"] = client.post("/session", json={"persona": "auditor-1"}).json()[
        "token"
    ]
    page.run()
    assert not page.exception, page.exception
    assert not page.error and len(page.tabs) == 5


def test_evaluation_page_data():
    client = TestClient(create_app(seed_demo(Store()), RagService.default()))
    assert client.get("/evaluation").status_code == 401
    token = client.post("/session", json={"persona": "auditor-1"}).json()["token"]
    body = client.get("/evaluation", headers={"Authorization": f"Bearer {token}"}).json()
    assert body["gates"]["v1"] != "READY" or release.locked_result()
    assert body["experiments"]["cases"] == 18
