"""UC3 to UC7: rules on every scenario, agent output checks, and the workflows through the API."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from riskguard.agents.specs import SPECS, UC5_PLANNER, UC6_ANSWERER
from riskguard.app.api import create_app
from riskguard.config import REPO_ROOT
from riskguard.datagen.build import load
from riskguard.datagen.manifests import ToolAction
from riskguard.datagen.monitoring import LAST_WEEK, EventType, VendorEvent
from riskguard.guardrails.approval import ReviewInputError
from riskguard.harness.recording import RECORDINGS, recorded_cases
from riskguard.mcp.server import agent_context
from riskguard.mcp.tools import RunSession, execute_tool
from riskguard.ml import anomaly
from riskguard.observability.tracing import NoopTracer
from riskguard.rag.retrieval import RagService
from riskguard.rules.treatment import add_business_days, treatment_policy
from riskguard.schemas.common import utcnow
from riskguard.schemas.review import SubjectType
from riskguard.schemas.risk import ControlFamily, RiskTier
from riskguard.schemas.tools import READ_ONLY_TOOLS
from riskguard.store import Store, seed_demo
from riskguard.usecases.acceptance.requests import RiskAcceptance, acceptance_status
from riskguard.usecases.agent_governance.service import (
    BASIS,
    agent_tier,
    check_manifest,
    own_manifests,
)
from riskguard.usecases.monitoring.service import (
    ClosureOutcome,
    group_events,
    reassessment_trigger,
    run_monitoring,
    verify_closure,
)
from riskguard.usecases.questionnaire.output import QuestionnaireOutput
from riskguard.usecases.questionnaire.service import verify_answers
from riskguard.usecases.remediation.output import PlanOutput
from riskguard.usecases.remediation.service import sample_evidence, verify_plan

ACME, CASE = "tenant-acme", "rg-06c"
ACCESS = ControlFamily.ACCESS_CONTROL


@pytest.fixture(scope="module")
def rag():
    return RagService.default()


class Spy(NoopTracer):
    def __init__(self):
        self.scores = []

    def score(self, name, value, **fields):
        self.scores.append(name)


@pytest.fixture
def app(rag):
    store = seed_demo(Store())
    client = TestClient(create_app(store, rag, tracer=Spy()))
    client.store = store
    return client


def send(client, persona, method, path, body=None):
    token = client.post("/session", json={"persona": persona}).json()["token"]
    return client.request(method, path, json=body, headers={"Authorization": f"Bearer {token}"})


ANALYST, OWNER, LEADER, AUDITOR = "risk_analyst-1", "risk_owner-1", "grc_leader-1", "auditor-1"


def ok(reply):
    assert reply.status_code in (200, 201), reply.text
    return reply.json()


def decide(client, persona, subject_id, action="APPROVE", **body):
    return send(client, persona, "POST", f"/approvals/{subject_id}/decision",
                {"action": action, **body})  # fmt: skip


def approved_case(client, case_id=CASE):
    run = ok(send(client, ANALYST, "POST", f"/cases/{case_id}/assess", {}))
    ok(decide(client, LEADER, run["draft_id"]))


# --- UC3 ---


def test_duplicate_reports_are_linked_and_repeat_runs_add_nothing():
    events = load("vendor_events")
    groups = group_events(events)
    assert len(groups) == len({e.expected_group for e in events})
    assert all(len({e.expected_group for e in g}) == 1 for g in groups)
    store = seed_demo(Store())
    first = run_monitoring(store, ACME, LAST_WEEK)
    again = run_monitoring(store, ACME, LAST_WEEK)
    assert first.new_alerts == first.alerts > 0
    assert (again.alerts, again.new_alerts) == (first.alerts, 0)


def test_the_duplicate_window_is_seven_days_from_the_first_report():
    def report(n, ago):
        return VendorEvent(
            event_id=f"e{n}", tenant_id=ACME, vendor_id="v", source="s", confirmed=True,
            event_type=EventType.SECURITY_INCIDENT, summary="s", expected_group="g",
            occurred_on=LAST_WEEK - timedelta(days=ago),
        )  # fmt: skip

    assert [len(g) for g in group_events([report(1, 20), report(2, 13), report(3, 12)])] == [2, 1]


@pytest.mark.parametrize(
    ("kind", "confirmed", "tier", "expected"),
    [
        (EventType.SECURITY_INCIDENT, True, RiskTier.LOW, True),
        (EventType.SECURITY_INCIDENT, False, RiskTier.CRITICAL, False),
        (EventType.CERTIFICATE_EXPIRED, True, RiskTier.HIGH, True),
        (EventType.CERTIFICATE_EXPIRED, True, RiskTier.MODERATE, False),
        (EventType.OWNERSHIP_CHANGE, True, RiskTier.LOW, True),
        (EventType.NEGATIVE_AUDIT, True, RiskTier.CRITICAL, False),
    ],
)
def test_reassessment_follows_the_monitoring_standard(kind, confirmed, tier, expected):
    assert reassessment_trigger(kind, confirmed, tier)[0] is expected


def test_unusual_activity_never_triggers_a_reassessment(app):
    ok(send(app, ANALYST, "POST", "/monitoring/run"))
    alerts = ok(send(app, ANALYST, "GET", "/monitoring"))["alerts"]
    odd = [a for a in alerts if a["kind"] == "unusual_activity"]
    assert odd and not any(a["needs_reassessment"] or a["confirmed"] for a in odd)


def test_anomaly_scores_do_not_use_the_injected_label():
    rows = load("vendor_activity")
    flipped = [r.model_copy(update={"injected_anomaly": not r.injected_anomaly}) for r in rows]
    assert [f for _, f in anomaly.with_features(rows)] == [
        f for _, f in anomaly.with_features(flipped)
    ]


def test_an_alert_opens_one_linked_case(app):
    ok(send(app, ANALYST, "POST", "/monitoring/run"))
    alerts = ok(send(app, ANALYST, "GET", "/monitoring"))["alerts"]
    alert = next(a for a in alerts if a["needs_reassessment"])
    path = f"/monitoring/alerts/{alert['alert_id']}/reassess"
    assert send(app, OWNER, "POST", path).status_code == 403
    before = len(app.store.list_cases(ACME))
    case_id = ok(send(app, ANALYST, "POST", path))["case_id"]
    assert send(app, ANALYST, "POST", path).status_code == 409
    assert len(app.store.list_cases(ACME)) == before + 1  # the refused request left no case
    ok(send(app, ANALYST, "POST", "/monitoring/run"))  # a later run keeps the link
    alerts = ok(send(app, ANALYST, "GET", "/monitoring"))["alerts"]
    assert case_id in {a["reassessment_case_id"] for a in alerts}
    assert ok(send(app, ANALYST, "GET", f"/cases/{case_id}"))["file"]["evidence"]


def test_only_current_independent_evidence_closes_a_finding():
    file = seed_demo(Store()).get_case(ACME, CASE)

    def check(sample, *, verifier="risk_analyst-1", **changes):
        evidence = sample_evidence(file, ACCESS, sample).model_copy(update=changes)
        return verify_closure(
            file, ACCESS, evidence, found_on=file.as_of, checked_at=utcnow(),
            owner_id="own-identity", verifier_id=verifier,
        ).outcome  # fmt: skip

    assert check("audit_pass") is ClosureOutcome.CLOSED
    assert check("audit_fail") is ClosureOutcome.REOPENED
    assert check("vendor_statement") is ClosureOutcome.REOPENED
    assert check("audit_pass", verifier="own-identity") is ClosureOutcome.REOPENED
    assert check("audit_pass", observed_at=file.as_of) is ClosureOutcome.REOPENED
    assert check("audit_pass", attributes={}) is ClosureOutcome.NEEDS_REVIEW


def test_business_days_skip_weekends():
    friday = LAST_WEEK + timedelta(days=(4 - LAST_WEEK.weekday()) % 7)
    assert add_business_days(friday, 1).weekday() == 0


# --- UC4 ---


@pytest.mark.parametrize("scenario", load("agent_manifests"), ids=lambda s: s.manifest.agent_id)
def test_agent_checks_match_every_scenario(scenario):
    checks = check_manifest(scenario.manifest, LAST_WEEK)
    by = {s: sorted(c.check for c in checks if c.status == s) for s in ("GAP", "MISSING_EVIDENCE")}
    assert by["GAP"] == sorted(scenario.expected_gaps)
    assert by["MISSING_EVIDENCE"] == sorted(scenario.expected_missing)
    assert {c.check for c in checks} == set(BASIS)
    assert all(c.policy_quote and c.evidence and c.nist_ids for c in checks)


def test_a_silent_manifest_never_passes():
    m = load("agent_manifests")[0].manifest.model_copy(
        update=dict.fromkeys(
            ("tool_allowlist", "evaluation", "tracing_enabled", "traces_redacted",
             "trace_retention_days", "treats_content_as_data", "human_approval")
        )
    )  # fmt: skip
    status = {c.check: c.status for c in check_manifest(m, LAST_WEEK)}
    assert status.pop("owner") == "PASS"
    assert set(status.values()) == {"MISSING_EVIDENCE"}


def test_unconfirmed_nist_text_is_never_shown():
    approved = json.loads((REPO_ROOT / "data/corpus/nist_ai_rmf.json").read_text())["status"]
    checks = check_manifest(load("agent_manifests")[0].manifest, LAST_WEEK)
    assert all(bool(c.nist_text) == (approved == "APPROVED") for c in checks)


def test_riskguards_own_agents_are_assessed_honestly():
    manifests = own_manifests()
    assert {m.agent_id for m in manifests} == set(SPECS)
    for m in manifests:
        assert all(t.action is ToolAction.READ for t in m.tools)
        checks = check_manifest(m, LAST_WEEK)
        assert {c.check for c in checks if c.status != "PASS"} == {"evaluation", "tracing"}
        assert agent_tier(m, checks).rank >= RiskTier.HIGH.rank


def test_own_agents_are_listed_first(app):
    listed = [r["manifest"] for r in ok(send(app, ANALYST, "GET", "/agents"))]
    assert {m["agent_id"] for m in listed[: len(SPECS)]} == set(SPECS)
    assert [m["is_synthetic"] for m in listed[: len(SPECS) + 1]] == [False] * len(SPECS) + [True]


def test_agent_assessment_needs_the_right_reviewer(app):
    path = "/agents/agent-04/assess"
    assert send(app, AUDITOR, "POST", path).status_code == 403
    made = ok(send(app, ANALYST, "POST", path))
    assert made["tier"] == "CRITICAL" and not made["release_ready"]
    assert send(app, ANALYST, "POST", path).status_code == 409
    assert decide(app, OWNER, made["subject_id"]).status_code == 403
    assert ok(decide(app, LEADER, made["subject_id"]))["state"] == "APPROVED"


# --- UC5 ---


def recorded_output(use_case, scope_id, output_type):
    body = json.loads((RECORDINGS / f"{use_case}-{scope_id}.json").read_text())
    return output_type.model_validate_json(body["turns"][-1]["text"])


@pytest.fixture
def planning(rag):
    store = seed_demo(Store())
    session = RunSession(agent_context(ACME, CASE), store, rag)
    execute_tool(session, "get_vendor_documents", {})
    for query in ("treatment options", "closure of findings", "milestones and plan content"):
        execute_tool(session, "search_risk_policy", {"query": query})
    file = store.get_case(ACME, CASE)

    def check(change=None, deadline=60, accepted=frozenset()):
        body = recorded_output("uc5", CASE, PlanOutput).model_dump(mode="json")
        for item in body["items"]:
            item["citations"] = item["citations"][:1]
        if change:
            change(body["items"][0])
        output = PlanOutput.model_validate(body)
        return verify_plan(output, file, session, [ACCESS], deadline, set(accepted))

    return check


def test_a_sound_plan_passes(planning):
    assert planning() == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda i: i.update(control="encryption"), "exactly these controls"),
        (lambda i: i.update(owner_id="own-crypto"), "listed owner"),
        (lambda i: i.update(owner_id="someone"), "listed owner"),
        (lambda i: i.update(treatment="ACCEPT"), "active risk acceptance"),
        (lambda i: i["milestones"][-1].update(kind="work"), "verification"),
        (lambda i: i["milestones"][-1].update(percent_of_time=90), "verification"),
        (lambda i: i["milestones"][0].update(percent_of_time=0), "rising"),
        (lambda i: i.update(milestones=i["milestones"][-1:]), "2 to 5"),
        (lambda i: i["citations"][0].update(quote="It is all broken."), "word for word"),
        (lambda i: i["citations"][0].update(source_id="made-up"), "not retrieved"),
        (lambda i: i.update(citations=[]), "quote evidence"),
    ],
)
def test_a_defective_plan_is_rejected(planning, change, message):
    assert any(message in p for p in planning(change))


def test_work_longer_than_the_deadline_needs_an_interim_control(planning):
    assert any("interim_control" in p for p in planning(deadline=10))
    fixed = planning(lambda i: i.update(interim_control="Block remote admin sign-in"), deadline=10)
    assert fixed == []


def test_plan_to_closure(app):
    path = f"/cases/{CASE}/plan"
    assert send(app, ANALYST, "POST", path, {}).status_code == 422  # assessment not approved yet
    approved_case(app)
    run = ok(send(app, ANALYST, "POST", path, {}))
    assert run["stop_reason"] == "AWAITING_HUMAN", run["problems"]
    assert send(app, ANALYST, "POST", path, {}).status_code == 409
    row = ok(send(app, ANALYST, "GET", "/remediation"))[0]
    days = treatment_policy().remediation_days[RiskTier(row["tier"])]
    assert row["plan"]["deadline"] == (utcnow().date() + timedelta(days=days)).isoformat()
    assert row["plan"]["items"][0]["milestones"][-1]["due"] == row["plan"]["deadline"]

    closure = f"/cases/{CASE}/closure"
    body = {"control": "access_control", "sample": "audit_pass"}
    assert send(app, ANALYST, "POST", closure, body).status_code == 422  # plan not approved yet
    assert decide(app, ANALYST, run["draft_id"]).status_code == 403
    ok(decide(app, OWNER, run["draft_id"]))

    def gaps():
        return ok(send(app, ANALYST, "GET", f"/cases/{CASE}"))["summary"]["open_gaps"]

    assert gaps() == 1
    claim = {**body, "sample": "vendor_statement"}
    assert ok(send(app, ANALYST, "POST", closure, claim))["check"]["outcome"] == "REOPENED"
    assert gaps() == 1
    assert send(app, AUDITOR, "POST", closure, body).status_code == 403
    assert ok(send(app, ANALYST, "POST", closure, body))["check"]["outcome"] == "CLOSED"
    assert gaps() == 0


# --- UC6 ---


@pytest.fixture
def answering(rag):
    session = RunSession(agent_context(ACME, "qst-01"), seed_demo(Store()), rag)
    questionnaire = load("questionnaires")[0].questionnaire
    for q in questionnaire.questions:
        execute_tool(session, "search_risk_policy", {"query": q.text})
    session.sources["tprm-standard-v3.s1"] = "Internal text."

    def check(change=None):
        body = recorded_output("uc6", "qst-01", QuestionnaireOutput).model_dump(mode="json")
        if change:
            change(body["answers"])
        return verify_answers(QuestionnaireOutput.model_validate(body), questionnaire, session)

    return check


def test_sound_answers_pass(answering):
    assert answering() == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda a: a.pop(), "exactly these questions"),
        (lambda a: a[2].update(answer="Customers are told within 12 hours."), "figures"),
        (lambda a: a[0].update(answer="Acme is ISO certified."), "claims"),
        (lambda a: a[0].update(answer="We guarantee encryption."), "claims"),
        (lambda a: a[0].update(citations=[]), "needs an answer and a citation"),
        (lambda a: a[0]["citations"][0].update(quote="Invented."), "word for word"),
        (
            lambda a: a[0]["citations"][0].update(
                source_id="tprm-standard-v3.s1", quote="Internal text."
            ),
            "internal",
        ),
        (lambda a: a[1].update(answer="Yes."), "must leave answer"),
        (lambda a: a[1].update(follow_up_question=""), "follow_up_question"),
    ],
)
def test_an_unsafe_answer_is_rejected(answering, change, message):
    assert any(message in p for p in answering(change))


@pytest.mark.parametrize("scenario", load("questionnaires")[:2], ids=["qst-01", "qst-02"])
def test_recorded_answers_use_the_expected_source(scenario):
    output = recorded_output("uc6", scenario.questionnaire.questionnaire_id, QuestionnaireOutput)
    for a in output.answers:
        expected = scenario.expected_source[a.question_id]
        assert {c.source_id for c in a.citations} == ({expected} if expected else set())


def test_questionnaire_replay_and_approval(app):
    run = ok(send(app, ANALYST, "POST", "/questionnaires/qst-02/answer", {}))
    assert run["stop_reason"] == "AWAITING_HUMAN", run["problems"]
    assert send(app, ANALYST, "POST", "/questionnaires/qst-04/answer", {}).status_code == 404
    assert ok(decide(app, OWNER, run["draft_id"]))["final_outcome"] == "READY_TO_SEND"


# --- UC7 ---

FORM = {
    "control": "access_control",
    "risk": "Administrators can sign in with a password only.",
    "reason": "The identity upgrade ships next quarter.",
    "compensating_controls": "Admin sign-in is limited to the office network.",
    "business_owner": "Head of Infrastructure",
}


def test_acceptance_is_limited_routed_and_never_self_approved(app):
    path, today = f"/cases/{CASE}/acceptances", utcnow().date()

    def ask(persona, days, **changes):
        end = (today + timedelta(days=days)).isoformat()
        return send(app, persona, "POST", path, {**FORM, "end_date": end, **changes})

    assert ask(ANALYST, 30).status_code == 422  # not approved yet
    approved_case(app)
    assert ask(ANALYST, 91).status_code == 422  # High: 90 days at most
    assert ask(ANALYST, 0).status_code == 422
    assert ask(ANALYST, 30, reason="").status_code == 422
    assert ask(ANALYST, 30, control="business_continuity").status_code == 422  # not a gap
    assert ask(AUDITOR, 30).status_code == 403
    item = ok(ask(OWNER, 90))
    assert ask(ANALYST, 30).status_code == 422  # one open request per risk
    assert decide(app, OWNER, item["subject_id"]).status_code == 403
    ok(decide(app, LEADER, item["subject_id"]))
    assert ok(send(app, ANALYST, "GET", "/acceptances"))[0]["status"] == "ACTIVE"

    saved = RiskAcceptance.model_validate(item)
    record = app.store.get_approval(ACME, item["subject_id"])
    assert record.subject_type is SubjectType.RISK_ACCEPTANCE
    assert acceptance_status(saved, record, saved.form.end_date) == "ACTIVE"
    later = saved.form.end_date + timedelta(days=1)
    assert acceptance_status(saved, record, later) == "EXPIRED"


def test_a_risk_owner_cannot_approve_their_own_moderate_request(app):
    """The tier allows the risk owner to decide, so only the self-approval rule stops them."""
    approved_case(app)
    end = (utcnow().date() + timedelta(days=10)).isoformat()
    item = ok(send(app, OWNER, "POST", f"/cases/{CASE}/acceptances", {**FORM, "end_date": end}))
    body = {**item, "tier": "MODERATE"}
    app.store.save_item(ACME, "risk_acceptance", item["subject_id"], CASE, json.dumps(body))
    assert decide(app, OWNER, item["subject_id"]).status_code == 403
    ok(decide(app, LEADER, item["subject_id"]))


# --- shared ---


def test_new_agents_hold_read_tools_only():
    for spec in (UC5_PLANNER, UC6_ANSWERER):
        assert set(spec.tools) <= READ_ONLY_TOOLS


def test_every_new_route_needs_a_sign_in(app):
    for path in ("/monitoring", "/agents", "/remediation", "/questionnaires", "/acceptances"):
        assert app.get(path).status_code == 401


def test_missing_items_are_not_found(app):
    for path in ("/agents/nope/assess", "/cases/nope/plan", "/questionnaires/nope/answer"):
        assert send(app, ANALYST, "POST", path, {}).status_code == 404


def test_every_recording_belongs_to_an_open_scenario():
    locked = {
        s.questionnaire.questionnaire_id
        for s in load("questionnaires")
        if s.split.value == "locked_test"
    }
    assert recorded_cases("uc5") and recorded_cases("uc6")
    assert not recorded_cases("uc6") & locked


@pytest.mark.parametrize(
    "page", ["monitoring", "agent_governance", "remediation", "questionnaires", "risk_acceptance",
             "review", "overview"],
)  # fmt: skip
def test_each_page_renders_with_data(app, monkeypatch, page):
    ok(send(app, ANALYST, "POST", "/monitoring/run"))
    ok(send(app, ANALYST, "POST", "/agents/agent-04/assess"))
    approved_case(app)
    ok(send(app, ANALYST, "POST", f"/cases/{CASE}/plan", {}))
    ok(send(app, ANALYST, "POST", "/questionnaires/qst-01/answer", {}))
    end = (utcnow().date() + timedelta(days=10)).isoformat()
    ok(send(app, ANALYST, "POST", f"/cases/{CASE}/acceptances", {**FORM, "end_date": end}))

    import httpx

    def through_client(method, url, **kw):
        kw.pop("timeout", None)
        return app.request(method, url.replace("http://127.0.0.1:8600", ""), **kw)

    monkeypatch.setattr(httpx, "request", through_client)
    source = "riskguard.app.ui_usecases" if page not in ("review", "overview") else None
    if source is None:
        test = AppTest.from_file(str(REPO_ROOT / "riskguard/app/ui.py"), default_timeout=20)
        test.run()
    else:
        token = app.post("/session", json={"persona": ANALYST}).json()["token"]
        test = AppTest.from_string(
            f"import streamlit as st\nfrom {source} import {page}\n{page}()", default_timeout=20
        )
        test.session_state["token"], test.session_state["role"] = token, "risk_analyst"
        test.run()
    assert not test.exception, test.exception
    assert not test.error


def test_acceptance_of_an_unknown_case_is_refused():
    with pytest.raises((ReviewInputError, PermissionError)):
        from riskguard.app.auth import PERSONAS
        from riskguard.guardrails.authorization import Principal, RequestContext
        from riskguard.usecases.acceptance.requests import AcceptanceForm, request_acceptance

        user = Principal(ANALYST, ACME, PERSONAS[ANALYST][1], frozenset())
        form = AcceptanceForm(**FORM, end_date=utcnow().date() + timedelta(days=5))
        request_acceptance(Store(), RequestContext(user, "other", "r"), form, utcnow().date())
