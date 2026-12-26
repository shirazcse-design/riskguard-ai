"""The How it works page: every use case explained, with results read from the reports."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from riskguard.agents.specs import SPECS
from riskguard.app.api import create_app
from riskguard.app.explain import AGENT, USE_CASES
from riskguard.app.ui_explain import RESULTS, results
from riskguard.config import REPO_ROOT
from riskguard.observability.tracing import NoopTracer
from riskguard.rag.retrieval import RagService
from riskguard.rules.policy import default_policy
from riskguard.rules.treatment import treatment_policy
from riskguard.store import Store, seed_demo


@pytest.fixture
def app():
    return TestClient(create_app(seed_demo(Store()), rag=RagService.default(), tracer=NoopTracer()))


@pytest.fixture
def page(app, monkeypatch):
    def through_test_client(method, url, json=None, headers=None, timeout=None):
        return app.request(method, httpx.URL(url).path, json=json, headers=headers)

    monkeypatch.setattr(httpx, "request", through_test_client)
    source = (REPO_ROOT / "riskguard/app/ui.py").read_text().replace(", default=True", "")
    opened = source.replace('title="How it works"', 'title="How it works", default=True')
    assert opened != source
    return AppTest.from_string(opened, default_timeout=60).run()


def test_overview_and_every_use_case_render_with_measured_results(page):
    assert not page.exception and page.title[0].value == "How it works"
    for u in USE_CASES:
        page.radio(key="explain").set_value(u.code).run()
        assert not page.exception, page.exception
        assert not page.error
        assert page.header[0].value == f"{u.code}. {u.title}"
        shown = page.dataframe[-1].value
        assert "Not measured" not in list(shown["Result"]), u.code


def test_a_missing_report_shows_as_not_measured():
    for code in RESULTS:
        assert results(code, {}) == [("Results", "Not measured")]


def test_the_text_matches_the_agents_policies_and_files():
    with_agent = {u.code.lower() for u in USE_CASES if AGENT in u.made_with}
    assert with_agent == {name.split("-")[1] for name in SPECS}
    text = {u.code: json.dumps(u.steps) for u in USE_CASES}
    policy, treatment = default_policy(), treatment_policy()
    w = policy.inherent_weights
    for value in (w.data_sensitivity, w.criticality, w.access_level, policy.max_control_reduction):
        assert f"{value:.0%}" in text["UC2"]
    for value in policy.tier_thresholds.values():
        assert f"{value:g}" in text["UC2"]
    assert all(str(v) in text["UC5"] for v in treatment.remediation_days.values())
    assert all(str(v) in text["UC7"] for v in treatment.acceptance_max_days.values())
    assert str(treatment.duplicate_event_days) in text["UC3"]
    for u in USE_CASES:
        for path in u.files:
            assert (REPO_ROOT / path).exists(), path
