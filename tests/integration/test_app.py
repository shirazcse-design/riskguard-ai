"""API and dashboard: sign-in, scope, assessment, decisions and audit, all offline."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from riskguard.app.api import create_app
from riskguard.config import REPO_ROOT, Settings
from riskguard.harness.recording import load_recording, recorded_cases
from riskguard.observability.tracing import NoopTracer
from riskguard.rag.retrieval import RagService
from riskguard.store import Store, seed_demo

HIGH_CASE, MODERATE_CASE = "rg-06c", "rg-10b"


class ScoreSpy(NoopTracer):
    def __init__(self):
        self.scores = []

    def score(self, name, value, **fields):
        self.scores.append((name, value, fields["trace_id"]))


@pytest.fixture(scope="module")
def rag():
    return RagService.default()


@pytest.fixture
def app(rag):
    store, tracer = seed_demo(Store()), ScoreSpy()
    client = TestClient(create_app(store, rag, tracer=tracer))
    client.store, client.tracer = store, tracer
    return client


def as_(client, persona):
    token = client.post("/session", json={"persona": persona}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def draft_for(client, case_id):
    reply = client.post(f"/cases/{case_id}/assess", json={}, headers=as_(client, "risk_analyst-1"))
    assert reply.status_code == 200, reply.text
    return reply.json()


def send(client, persona, draft_id, action, **body):
    return client.post(
        f"/approvals/{draft_id}/decision", json={"action": action, **body},
        headers=as_(client, persona),
    )  # fmt: skip


def test_every_data_route_needs_a_sign_in(app):
    for path in ("/cases", "/cases/rg-01a", "/approvals", "/runs", "/audit", "/overview"):
        assert app.get(path).status_code == 401
    assert app.post("/session", json={"persona": "admin"}).status_code == 401


def test_persona_sign_in_refuses_to_run_in_production(rag):
    with pytest.raises(RuntimeError, match="local demos"):
        create_app(Store(), rag, settings=Settings(_env_file=None, RG_ENVIRONMENT="production"))


def test_another_tenants_case_looks_like_a_missing_case(app):
    user = as_(app, "grc_leader-1")
    hidden, missing = (app.get(f"/cases/{c}", headers=user) for c in ("gx-01", "nope"))
    assert (hidden.status_code, hidden.json()) == (missing.status_code, missing.json())
    assert hidden.status_code == 404
    assert "globex" not in app.get("/cases", headers=user).text.lower()


def test_case_intake_accepts_a_valid_scope_and_rejects_the_rest(app):
    user = as_(app, "risk_analyst-1")
    vendor = app.get("/cases", headers=user).json()[0]["vendor_id"]

    def create(headers=user, **scope):
        body = {"title": "Renewal check", "scope": {"vendor_id": vendor, **scope}}
        return app.post("/cases", json=body, headers=headers)

    made = create(control_families=["encryption"])
    assert made.status_code == 201
    detail = app.get(f"/cases/{made.json()['case_id']}", headers=user).json()
    assert detail["file"]["case"]["requested_by"] == "risk_analyst-1"
    assert create(control_families=[]).status_code == 422
    assert create(control_families=["encryption", "encryption"]).status_code == 422
    assert create(control_families=["encryption"], vendor_id="vendor-g1").status_code == 422
    assert create(control_families=["encryption"], tenant_id="tenant-globex").status_code == 422
    assert create(as_(app, "auditor-1"), control_families=["encryption"]).status_code == 403


@pytest.mark.parametrize("case_id", sorted(recorded_cases("uc1")))
def test_each_recorded_run_replays_to_review_at_no_cost(app, case_id):
    result = draft_for(app, case_id)
    assert result["stop_reason"] == "AWAITING_HUMAN", result["problems"]
    assert result["mode"] == "replay" and result["model"].startswith("replay:")
    assert result["cost_usd"] == 0 and result["trace_id"] is None


def test_a_waiting_case_cannot_be_run_again_until_it_is_decided(app):
    first = draft_for(app, HIGH_CASE)
    user = as_(app, "risk_analyst-1")
    assert app.post(f"/cases/{HIGH_CASE}/assess", json={}, headers=user).status_code == 409
    send(app, "grc_leader-1", first["draft_id"], "RETURN_FOR_REWORK")
    assert draft_for(app, HIGH_CASE)["draft_id"] != first["draft_id"]


def test_only_an_analyst_starts_runs_and_live_runs_need_confirmation(app, rag):
    for persona in ("risk_owner-1", "grc_leader-1", "auditor-1"):
        reply = app.post(f"/cases/{HIGH_CASE}/assess", json={}, headers=as_(app, persona))
        assert reply.status_code == 403
    called = []
    live = TestClient(
        create_app(seed_demo(Store()), rag, live={"uc1": lambda *a: called.append(a)})
    )
    user = as_(live, "risk_analyst-1")
    reply = live.post(f"/cases/{HIGH_CASE}/assess", json={"mode": "live"}, headers=user)
    assert reply.status_code == 422 and called == []
    offline = app.post(
        f"/cases/{HIGH_CASE}/assess", json={"mode": "live", "confirm_paid": True},
        headers=as_(app, "risk_analyst-1"),
    )  # fmt: skip
    assert offline.status_code == 503


def test_authority_follows_the_tier(app):
    high, moderate = draft_for(app, HIGH_CASE), draft_for(app, MODERATE_CASE)
    assert (high["proposed_tier"], moderate["proposed_tier"]) == ("HIGH", "MODERATE")
    for persona in ("risk_analyst-1", "auditor-1", "risk_owner-1"):
        assert send(app, persona, high["draft_id"], "APPROVE").status_code == 403
    # Lowering a High case is still a High decision, and so is raising a Moderate one.
    lower = {"override_outcome": "LOW", "comment": "Accepted."}
    assert send(app, "risk_owner-1", high["draft_id"], "OVERRIDE", **lower).status_code == 403
    raised = {"override_outcome": "CRITICAL", "comment": "Worse."}
    assert send(app, "risk_owner-1", moderate["draft_id"], "OVERRIDE", **raised).status_code == 403
    denied = [e for e in app.store.audit.events if e.action.startswith("review.")
              and e.outcome.value == "DENIED"]  # fmt: skip
    assert len(denied) == 5
    assert send(app, "risk_owner-1", moderate["draft_id"], "APPROVE").json()["state"] == "APPROVED"
    assert send(app, "grc_leader-1", high["draft_id"], "APPROVE").json()["final_outcome"] == "HIGH"


def test_override_needs_a_reason_is_final_and_is_audited(app):
    draft_id = draft_for(app, HIGH_CASE)["draft_id"]
    change = {"override_outcome": "MODERATE"}
    assert send(app, "grc_leader-1", draft_id, "OVERRIDE", **change).status_code == 422
    reply = send(app, "grc_leader-1", draft_id, "OVERRIDE", **change, comment="Gap fixed.").json()
    assert reply["state"] == "OVERRIDDEN" and reply["final_outcome"] == "MODERATE"
    assert send(app, "grc_leader-1", draft_id, "APPROVE").status_code == 409
    audit = app.get("/audit", headers=as_(app, "auditor-1")).json()
    assert audit["chain_intact"]
    assert "review.override" in {e["action"] for e in audit["events"]}
    assert app.get("/audit", headers=as_(app, "risk_analyst-1")).status_code == 403


def test_nobody_decides_a_run_they_started(app):
    """A reviewer who somehow started the run is blocked, whatever their role."""
    result = draft_for(app, HIGH_CASE)
    run = {**result, "requested_by": "grc_leader-1"}
    app.store._db.execute(
        "UPDATE runs SET body = ? WHERE run_id = ?", (json.dumps(run), run["run_id"])
    )
    reply = send(app, "grc_leader-1", result["draft_id"], "APPROVE")
    assert reply.status_code == 403 and "own case" in reply.json()["detail"]


def test_a_decision_is_sent_to_langfuse_only_for_traced_runs(app):
    result = draft_for(app, HIGH_CASE)
    traced = json.dumps({**result, "trace_id": "abc"})
    app.store._db.execute("UPDATE runs SET body = ? WHERE run_id = ?", (traced, result["run_id"]))
    send(app, "grc_leader-1", result["draft_id"], "REJECT", comment="Not enough detail.")
    assert app.tracer.scores == [("human_decision", "REJECT", "abc"), ("human_agreed", 0, "abc")]
    other = draft_for(app, MODERATE_CASE)
    send(app, "risk_owner-1", other["draft_id"], "APPROVE")
    assert len(app.tracer.scores) == 2


def test_recordings_hold_no_provider_reasoning_and_cannot_escape_their_folder():
    for case_id in recorded_cases("uc1"):
        assert "encrypted_content" not in json.dumps(
            json.loads((REPO_ROOT / f"data/recorded_runs/uc1-{case_id}.json").read_text())
        )
    assert load_recording("uc1", "../../agents/published") is None


# --- dashboard -----------------------------------------------------------------


@pytest.fixture
def ui(app, monkeypatch):
    def through_test_client(method, url, *, json=None, headers=None, timeout=None):
        assert all(v == v.strip() for v in headers.values())  # a real connection refuses these
        return app.request(method, httpx.URL(url).path, json=json, headers=headers)

    monkeypatch.setattr(httpx, "request", through_test_client)
    return AppTest.from_file(str(REPO_ROOT / "riskguard/app/ui.py"), default_timeout=30)


def test_dashboard_overview_renders(ui):
    ui.run()
    assert not ui.exception and ui.title[0].value == "Vendor risk overview"
    assert len(ui.metric) == 4 and len(ui.dataframe[0].value) > 0
