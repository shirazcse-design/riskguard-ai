"""The Run use cases page: all seven use cases, clicked through in the real dashboard, offline."""

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from riskguard.app.api import create_app
from riskguard.config import REPO_ROOT
from riskguard.observability.tracing import NoopTracer
from riskguard.rag.retrieval import RagService
from riskguard.store import Store, seed_demo


@pytest.fixture
def store():
    return seed_demo(Store())


@pytest.fixture
def page(store, monkeypatch):
    app = TestClient(create_app(store, rag=RagService.default(), tracer=NoopTracer()))

    def through_test_client(method, url, json=None, headers=None, timeout=None):
        return app.request(method, httpx.URL(url).path, json=json, headers=headers)

    monkeypatch.setattr(httpx, "request", through_test_client)
    # AppTest cannot open a function page, so make this one the page that opens first.
    source = (REPO_ROOT / "riskguard/app/ui.py").read_text()
    source = source.replace(", default=True", "")
    opened = source.replace('title="Run use cases"', 'title="Run use cases", default=True')
    assert opened != source
    return AppTest.from_string(opened, default_timeout=60).run()


def click(page, label):
    button = next(b for b in page.button if b.label.startswith(label))
    button.click().run()
    assert not page.exception, page.exception
    assert not page.error, [e.value for e in page.error]


def statuses(page):
    return [s.split(" ", 1)[1] for s in page.dataframe[0].value["Status"]]


def test_all_seven_use_cases_run_from_one_page(page, store):
    assert not page.exception and page.title[0].value == "Run all use cases"
    ready, blocked = "Ready to run", "Needs an approved gap"
    assert statuses(page) == [ready] * 4 + [blocked, ready, blocked]

    click(page, "Assess Harborline")
    assert statuses(page)[0] == "Needs your decision"
    click(page, "Approve as High (GRC leader)")
    assert page.session_state["role"] == "grc_leader"
    assert page.sidebar.selectbox[0].value == "grc_leader-1"  # the sidebar shows who acts
    click(page, "Score this vendor")
    click(page, "Check all vendors")
    assert page.session_state["role"] == "risk_analyst"
    click(page, "Check this agent")
    click(page, "Approve")
    click(page, "Draft the plan")
    click(page, "Approve")
    click(page, "Draft the answers")
    click(page, "Approve")
    click(page, "Request acceptance")
    click(page, "Approve")
    assert statuses(page) == ["Done"] * 7

    approvals = store.list_approvals("tenant-acme")
    assert len(approvals) == 5 and {a.state.value for a in approvals} == {"APPROVED"}
    for a in approvals:  # nobody approved their own request
        assert a.history[-1].actor_id != a.history[0].actor_id
    store.audit.verify()


def test_a_rejection_needs_a_reason_and_keeps_later_steps_blocked(page):
    click(page, "Assess Harborline")
    assert next(b for b in page.button if b.label == "Confirm rejection").disabled
    page.text_input(key="why-1").set_value("The evidence is too old.").run()
    click(page, "Confirm rejection")
    assert statuses(page)[0] == "Done"
    assert statuses(page)[4] == statuses(page)[6] == "Needs an approved gap"


def test_live_runs_stay_off_when_the_app_was_started_without_them(page):
    assert page.radio(key="run-live").disabled and page.radio(key="run-live").value is False


@pytest.mark.parametrize("case_id", ["rg-01c", "rg-10b", "rg-15c", "rg-20c"])
def test_every_recorded_case_opens_and_runs(page, case_id):
    page.selectbox(key="run-case").select(case_id).run()
    click(page, "Assess ")
    assert statuses(page)[0] in ("Needs your decision", "Ready to run")
