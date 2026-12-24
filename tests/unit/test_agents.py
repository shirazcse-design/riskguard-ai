"""Agent definitions, the Foundry connector, the harness and monitoring, all offline."""

import json
from types import SimpleNamespace

import pytest

from riskguard.agents import foundry
from riskguard.agents.foundry import AgentNotPublished, FoundryAgent, PublishedAgent
from riskguard.agents.specs import EXPERIMENTS, SPECS, UC1_ASSESSOR, UC1_DESIGNS, definition_hash
from riskguard.config import Settings
from riskguard.observability import monitoring
from riskguard.providers.base import ModelRequest, user_message
from riskguard.providers.spend import SpendCapExceeded, SpendLedger
from riskguard.schemas.tools import DRAFT_WRITE_TOOLS

REQUEST = ModelRequest(
    instructions="x", input_items=[user_message("hi")], max_output_tokens=100, purpose="uc1.assess"
)


def test_published_versions_match_the_repo():
    """Fails when a prompt, tool or schema changed without publishing a new Foundry version."""
    registry = foundry.load_registry()
    known = {a.name for d in UC1_DESIGNS.values() for a in d.agents}  # earlier designs may stay
    needed = set(SPECS) | set(EXPERIMENTS)
    assert needed <= set(registry) <= needed | known
    for spec in [*SPECS.values(), *EXPERIMENTS.values()]:
        entry = registry[spec.name]
        assert entry.definition_sha256 == definition_hash(spec.definition(entry.model))
        assert entry.prompt_version == spec.prompt_version


def test_agents_hold_no_write_or_decision_tools():
    for spec in [*SPECS.values(), *EXPERIMENTS.values()]:
        assert not set(spec.tools) & DRAFT_WRITE_TOOLS
        assert "tenant_id" not in json.dumps(spec.definition("m")["tools"])


def test_an_unpublished_change_does_not_run(monkeypatch, tmp_path):
    monkeypatch.setattr(foundry, "REGISTRY", tmp_path / "published.json")
    with pytest.raises(AgentNotPublished):
        foundry.published(UC1_ASSESSOR, "small")
    created = []

    def create_version(**kwargs):
        created.append(kwargs)
        return SimpleNamespace(version=7)

    client = SimpleNamespace(agents=SimpleNamespace(create_version=create_version))
    foundry.publish(client, UC1_ASSESSOR, "small")
    assert foundry.published(UC1_ASSESSOR, "small").version == "7"
    assert created[0]["agent_name"] == UC1_ASSESSOR.name
    with pytest.raises(AgentNotPublished):  # another deployment is another definition
        foundry.published(UC1_ASSESSOR, "large")


def _agent(tmp_path, sent, cap=1.0):
    def create(**kwargs):
        sent.append(kwargs)
        usage = SimpleNamespace(input_tokens=50, output_tokens=10, input_tokens_details=None)
        return SimpleNamespace(output=[], output_text="done", usage=usage, status="completed")

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    entry = PublishedAgent(
        name=UC1_ASSESSOR.name, version="3", model="small", prompt_version="p",
        definition_sha256="0" * 64,
    )  # fmt: skip
    ledger = SpendLedger(tmp_path / "spend.db", cap_usd=cap)
    return FoundryAgent(UC1_ASSESSOR, entry, client, ledger), ledger


def test_foundry_agent_pins_the_version_and_records_spend(tmp_path):
    sent = []
    agent, ledger = _agent(tmp_path, sent)
    turn = agent.complete(REQUEST)
    assert sent[0]["extra_body"]["agent_reference"] == {
        "type": "agent_reference", "name": UC1_ASSESSOR.name, "version": "3"
    }  # fmt: skip
    assert sent[0]["store"] is False
    assert turn.text == "done" and turn.cost_usd > 0
    assert ledger.committed_usd == pytest.approx(turn.cost_usd)


def test_foundry_agent_stops_at_the_spend_cap(tmp_path):
    sent = []
    agent, _ = _agent(tmp_path, sent, cap=0.0001)
    with pytest.raises(SpendCapExceeded):
        agent.complete(REQUEST)
    assert sent == []


def test_project_endpoint_is_derived_or_explicit():
    base = {"_env_file": None, "azure_openai_endpoint": "https://demo.openai.azure.com/"}
    expected = "https://demo.services.ai.azure.com/api/projects/riskguard-ai"
    assert Settings(**base).project_endpoint() == expected
    assert Settings(**base, foundry_project_endpoint="https://x").project_endpoint() == "https://x"


def _langfuse(review_rate, runs=4):
    def metrics(query):
        q = json.loads(query)
        assert monitoring.TAG in q["filters"]
        if q["view"] == "scores-numeric":
            names = {**dict.fromkeys(monitoring.CHECKS, 1), "reached_human_review": review_rate}
            return SimpleNamespace(data=[{"name": n, "avg_value": v} for n, v in names.items()])
        if q["dimensions"]:
            rows = [{"name": "tool.x", "level": "ERROR", "count_count": "2"}]
        elif q["metrics"][0]["measure"] == "count":
            rows = [{"count_count": str(runs), "p95_latency": 9000 if runs else None}]
        else:
            rows = [{"sum_totalCost": 0.04, "sum_totalTokens": "4000"}]
        return SimpleNamespace(data=rows)

    return SimpleNamespace(api=SimpleNamespace(metrics=SimpleNamespace(metrics=metrics)))


def test_health_check_alerts_on_a_broken_limit_or_no_runs():
    good = monitoring.health(_langfuse(1.0))
    assert good.healthy and good.problems == {"tool.x": 2}
    bad = monitoring.health(_langfuse(0.5))
    assert not bad.healthy and "ALERT reached human review" in monitoring.render(bad)
    assert not monitoring.health(_langfuse(1.0, runs=0)).healthy


def test_dashboard_charts_cover_only_agent_traffic():
    charts = monitoring.widgets()
    assert len({c["name"] for c in charts}) == len(charts)
    assert all(monitoring.TAG in c["filters"] for c in charts)
    assert all(name.startswith(monitoring.AGENTS["value"]) for name in SPECS)
