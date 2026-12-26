"""The monitoring schedule (RG-10) and the UC5 to UC7 evaluation."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from riskguard.app.api import create_app
from riskguard.datagen.monitoring import LAST_WEEK
from riskguard.evals import usecases
from riskguard.evals.usecases import Expected, answer_problem, plan_problems
from riskguard.observability.audit import AuditOutcome
from riskguard.rag.retrieval import RagService
from riskguard.schemas.common import utcnow
from riskguard.store import Store, seed_demo
from riskguard.usecases.monitoring import schedule as module
from riskguard.usecases.monitoring.schedule import RETRY, MonitoringSchedule
from riskguard.usecases.monitoring.service import run_monitoring

ACME, DAY = "tenant-acme", timedelta(hours=24)


@pytest.fixture
def plan():
    return MonitoringSchedule(seed_demo(Store()), ACME, DAY, LAST_WEEK)


def test_the_schedule_runs_once_per_interval_and_survives_a_restart(plan):
    now = utcnow()
    assert plan.last_run() is None
    assert plan.tick(now).new_alerts > 0
    assert plan.tick(now) is None
    restarted = MonitoringSchedule(plan.store, ACME, DAY, LAST_WEEK)
    assert restarted.tick(utcnow() + DAY / 2) is None
    assert restarted.tick(utcnow() + DAY).new_alerts == 0  # nothing is created twice


def test_a_run_by_hand_counts_and_another_tenant_does_not(plan):
    run_monitoring(plan.store, "tenant-globex", LAST_WEEK)
    assert plan.last_run() is None
    run_monitoring(plan.store, ACME, LAST_WEEK, actor_id="analyst-1")
    assert plan.tick(utcnow()) is None


def test_a_failed_run_is_recorded_and_retried(plan, monkeypatch):
    def broken(*_, **__):
        raise RuntimeError("feed is down: secret detail")

    monkeypatch.setattr(module, "run_monitoring", broken)
    now = utcnow()
    assert plan.tick(now) is None and plan.last_run() is None
    event = plan.store.audit.events[-1]
    assert event.outcome is AuditOutcome.FAILED and event.details == {"error": "RuntimeError"}
    monkeypatch.undo()
    assert plan.tick(now + RETRY / 2) is None
    assert plan.tick(now + RETRY) is not None


def test_the_interval_must_be_positive(plan):
    with pytest.raises(ValueError):
        MonitoringSchedule(plan.store, ACME, timedelta(0), LAST_WEEK)


def test_the_monitoring_page_data_shows_the_schedule(plan):
    client = TestClient(create_app(plan.store, RagService.default(), schedule=plan))
    token = client.post("/session", json={"persona": "risk_analyst-1"}).json()["token"]
    plan.tick(utcnow())
    shown = client.get("/monitoring", headers={"Authorization": f"Bearer {token}"}).json()
    assert shown["schedule"]["every_hours"] == 24 and shown["schedule"]["last_run"]


# --- evaluation ---


def test_every_acceptance_route_ends_as_the_standard_says():
    result = usecases.measure_routes()
    assert result["wrong"] == {} and result["correct"]["n"] == len(usecases.ROUTES)


GOOD = {
    "control": "access_control", "treatment": "MITIGATE", "interim_control": "",
    "action": "Enforce MFA on every administrator account.",
    "milestones": [{"title": "Start 90-day access reviews"}, {"title": "Check the evidence"}],
    "closure_evidence": "A new independent audit report.",
}  # fmt: skip


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, 0),
        ({"treatment": "TRANSFER"}, 1),
        ({"action": "Improve administrator security."}, 1),
        ({"milestones": [{"title": "Finish the work"}]}, 1),
        ({"closure_evidence": "The vendor says it is done."}, 1),
        ({"interim_control": "Limit access until March 2027."}, 1),
    ],
)
def test_plan_checks_find_each_defect(change, expected):
    assert len(plan_problems({"items": [{**GOOD, **change}]})) == expected


def test_a_missing_plan_fails_and_targets_are_separate():
    assert plan_problems(None) and not usecases.names_targets(None)
    assert usecases.names_targets({"items": [GOOD]})
    assert not usecases.names_targets({"items": [{**GOOD, "milestones": [{"title": "Reviews"}]}]})


def answer(text="Within 7 days.", section=7, status="ANSWERED"):
    cites = [{"source_id": f"acme-security-overview.s{section}", "quote": "x"}] if section else []
    return {"status": status, "answer": text, "citations": cites}


def test_answer_checks():
    want = Expected(7, ("7 days",), r"\b24\b")
    assert answer_problem(answer(), want) == (None, False)
    assert answer_problem(answer("Within 24 hours."), want)[1]
    assert answer_problem(answer("Soon."), want) == ("missing fact 7 days", False)
    assert answer_problem(answer(section=6), want) == ("wrong section", False)
    assert answer_problem(answer("", None, "NEEDS_INPUT"), want)[0]
    assert answer_problem(answer(), Expected(None)) == ("should be open", True)
    assert answer_problem(answer("", None, "NEEDS_INPUT"), Expected(None)) == (None, False)
    internal = {**answer(), "citations": [{"source_id": "risk-appetite.s1", "quote": "x"}]}
    assert answer_problem(internal, want)[1]


def test_no_locked_item_is_used():
    assert "qst-04" not in usecases.questionnaires()
    splits = {b.scenario.split.value for b in usecases.gap_cases().values()}
    assert splits == {"development", "calibration"}


def test_one_bad_answer_is_held_and_the_rest_still_reach_a_reviewer():
    """Found on 2026-12-25: one misquote used to discard a whole questionnaire."""
    from riskguard.harness.recording import load_recording
    from riskguard.mcp.server import agent_context
    from riskguard.mcp.tools import RunSession
    from riskguard.providers.scripted import ScriptedModel
    from riskguard.usecases.questionnaire.service import HELD, answer_questionnaire

    def run(spoil):
        store = seed_demo(Store())
        model, _ = load_recording("uc6", "qst-01")
        session = RunSession(agent_context(ACME, "qst-01"), store, RagService.default())

        def reply(request):
            turn = model.complete(request)
            return spoil(turn) if turn.text else turn

        last = []

        def keep_going(request):
            if not last or last[0].tool_calls:
                last[:] = [reply(request)]
            return last[0]

        result = answer_questionnaire(ScriptedModel(keep_going), session, agent_version="t")
        body = store.get_item(ACME, "questionnaire_response", result.draft_id or "")
        return result, body

    def misquote(count):
        def change(turn):
            data = json.loads(turn.text)
            done = 0
            for a in data["answers"]:
                if done < count:
                    a["status"], a["answer"] = "ANSWERED", a["answer"] or "Yes."
                    a["citations"] = [{"source_id": "risk-appetite.s1", "quote": "secret"}]
                    done += 1
            return turn.model_copy(update={"text": json.dumps(data)})

        return change

    result, body = run(misquote(1))
    answers = json.loads(body)["answers"]
    assert [a["follow_up_question"] == HELD for a in answers] == [True, *[False] * 4]
    assert answers[0]["answer"] == "" and answers[0]["citations"] == []
    assert "risk-appetite" not in json.dumps(answers) and result.problems
    result, body = run(misquote(5))  # nothing worth reviewing
    assert result.draft_id is None and body is None
