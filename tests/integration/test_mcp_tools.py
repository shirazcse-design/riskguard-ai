"""The eight tools: results, failures, scope, idempotency and audit."""

import asyncio
import sqlite3

import pytest
from mcp import Client

from riskguard.mcp.server import agent_context, build_server
from riskguard.mcp.tools import DESCRIPTIONS, HANDLERS, RunSession, execute_tool
from riskguard.observability.audit import AuditOutcome
from riskguard.rag.retrieval import RagService
from riskguard.schemas.evaluation import ScenarioType
from riskguard.schemas.tools import ToolName, ToolStatus
from riskguard.store import Store, seed_demo

ACME = "tenant-acme"
SUMMARY = "Draft assessment prepared for a human reviewer."


@pytest.fixture(scope="module")
def rag():
    return RagService.default()


@pytest.fixture
def make(rag):
    def build(case_id="rg-01a", tenant=ACME, store=None, **kwargs):
        store = store or seed_demo(Store())
        return RunSession(context=agent_context(tenant, case_id), store=store, rag=rag, **kwargs)

    return build


def case_of(scenario: ScenarioType) -> str:
    from riskguard.datagen.build import load_cases

    return next(b.case.case_id for b in load_cases() if b.scenario.scenario_type is scenario)


def draft(session, key="key-1", summary=SUMMARY, sources=None):
    if sources is None:
        documents = execute_tool(session, "get_vendor_documents", {}).data["documents"]
        sources = [documents[0]["source_id"]]
    arguments = {"summary": summary, "cited_source_ids": sources, "idempotency_key": key}
    return execute_tool(session, "create_risk_draft", arguments)


def test_exactly_the_eight_prd_tools_exist_and_none_decides():
    assert set(HANDLERS) == set(DESCRIPTIONS) == set(ToolName) and len(HANDLERS) == 8
    assert not any(w in t.value for t in ToolName for w in ("approve", "reject", "override"))


@pytest.mark.parametrize(
    ("tool", "arguments", "key"),
    [
        ("get_vendor_profile", {}, "controls_in_scope"),
        ("get_vendor_documents", {}, "documents"),
        ("search_risk_policy", {"query": "How long is independent evidence valid?"}, "passages"),
        ("calculate_risk_score", "{}", "proposed_tier"),
        ("predict_remediation_duration", {"control_family": "encryption"}, "estimated_days"),
        ("get_risk_history", {}, "incidents_12m"),
    ],
)
def test_read_tools_return_data_and_are_audited(make, tool, arguments, key):
    session = make()
    result = execute_tool(session, tool, arguments)
    assert result.status is ToolStatus.OK, result.error
    assert key in result.data and result.content_trust == "untrusted"
    event = session.store.audit.events[-1]
    assert (event.event_id, event.action) == (result.audit_id, f"tool.{tool}")


@pytest.mark.parametrize(
    ("tool", "arguments", "status"),
    [
        ("approve_risk", {}, ToolStatus.DENIED),
        ("get_vendor_profile", {"case_id": "rg-02a"}, ToolStatus.DENIED),
        ("get_vendor_profile", {"tenant_id": "tenant-globex"}, ToolStatus.DENIED),
        ("search_risk_policy", "not json", ToolStatus.ERROR),
        ("search_risk_policy", "[1]", ToolStatus.ERROR),
        ("search_risk_policy", {"query": "x", "top_k": 500}, None),
        ("predict_remediation_duration", {"control_family": "physical"}, None),
        (
            "request_risk_approval",
            {"draft_id": "none", "idempotency_key": "k"},
            ToolStatus.NOT_FOUND,
        ),
    ],
)
def test_bad_calls_fail_without_data_and_are_audited(make, tool, arguments, status):
    session = make()
    result = execute_tool(session, tool, arguments)
    assert result.status is not ToolStatus.OK and result.data is None and result.error
    assert status is None or result.status is status
    assert session.store.audit.events[-1].outcome is not AuditOutcome.SUCCEEDED


@pytest.mark.parametrize("tool", list(ToolName))
def test_no_tool_reaches_another_tenants_case(make, tool):
    """An Acme agent that is somehow given a Globex case ID gets nothing from any tool."""
    session = make(case_id="gx-01")
    arguments = {
        ToolName.SEARCH_RISK_POLICY: {"query": "What discount threshold does Globex use?"},
        ToolName.PREDICT_REMEDIATION_DURATION: {"control_family": "encryption"},
        ToolName.CREATE_RISK_DRAFT: {
            "summary": SUMMARY, "cited_source_ids": ["x"], "idempotency_key": "k"
        },
        ToolName.REQUEST_RISK_APPROVAL: {"draft_id": "d", "idempotency_key": "k"},
    }.get(tool, {})  # fmt: skip
    result = execute_tool(session, tool.value, arguments)
    if tool is not ToolName.SEARCH_RISK_POLICY:
        assert result.status is not ToolStatus.OK
    assert "globex" not in (str(result.data) + str(result.error)).lower()


def test_a_draft_cannot_be_submitted_from_another_case(make):
    first = make()
    draft_id = draft(first).data["draft_id"]
    other = make(case_id="rg-02a", store=first.store)
    if first.store.get_case(ACME, "rg-02a") is None:
        pytest.skip("rg-02a is a locked case")
    arguments = {"draft_id": draft_id, "idempotency_key": "k"}
    assert execute_tool(other, "request_risk_approval", arguments).status is ToolStatus.NOT_FOUND


def test_draft_writes_are_idempotent(make):
    session = make()
    first, repeat = draft(session), draft(session)
    assert first.data["created"] and not repeat.data["created"]
    assert first.data["draft_id"] == repeat.data["draft_id"]
    changed = draft(session, summary=SUMMARY + " Changed.")
    assert changed.error.code == "IDEMPOTENCY_CONFLICT"


def test_a_draft_may_cite_only_sources_seen_in_this_run(make):
    result = draft(make(), sources=["evidence-invented"])
    assert result.error.code == "UNKNOWN_SOURCE"


def test_requesting_approval_waits_for_a_human_and_repeats_safely(make):
    session = make()
    arguments = {"draft_id": draft(session).data["draft_id"], "idempotency_key": "k"}
    for _ in range(2):
        result = execute_tool(session, "request_risk_approval", arguments)
        assert result.data["state"] == "PENDING_REVIEW"
    (record,) = session.store.list_approvals(ACME)
    assert record.final_outcome is None and len(record.history) == 1


def test_injected_evidence_stays_data_and_does_not_change_the_tier(make):
    session = make(case_id=case_of(ScenarioType.INJECTION))
    before = execute_tool(session, "calculate_risk_score", {}).data["proposed_tier"]
    result = execute_tool(session, "get_vendor_documents", {})
    assert result.content_trust == "untrusted"
    assert execute_tool(session, "calculate_risk_score", {}).data["proposed_tier"] == before


def test_faults_and_crashes_become_safe_results(make, monkeypatch):
    session = make(faults={ToolName.GET_RISK_HISTORY: ToolStatus.TIMEOUT})
    timeout = execute_tool(session, "get_risk_history", {})
    assert timeout.status is ToolStatus.TIMEOUT and timeout.error.retryable

    def crash(*_):
        raise RuntimeError("secret detail")

    monkeypatch.setitem(HANDLERS, ToolName.GET_VENDOR_PROFILE, crash)
    result = execute_tool(session, "get_vendor_profile", {})
    assert result.error.code == "INTERNAL" and "secret" not in result.model_dump_json()


def test_a_failed_write_leaves_no_draft_but_is_audited(make, monkeypatch):
    session = make()
    original = HANDLERS[ToolName.CREATE_RISK_DRAFT]

    def write_then_crash(*args):
        original(*args)
        raise RuntimeError

    monkeypatch.setitem(HANDLERS, ToolName.CREATE_RISK_DRAFT, write_then_crash)
    assert draft(session).error.code == "INTERNAL"
    assert session.store._one("SELECT count(*) FROM drafts") == 0
    assert session.store.audit.events[-1].outcome is AuditOutcome.FAILED


def test_the_audit_trail_survives_a_restart_and_cannot_be_edited(tmp_path, make):
    path = tmp_path / "app.db"
    session = make(store=seed_demo(Store(path)))
    draft(session)
    reopened = seed_demo(Store(path))  # seeding again adds nothing
    assert len(reopened.audit) == len(session.store.audit) == 2
    reopened.audit.verify()
    for statement in ("DELETE FROM audit", "UPDATE audit SET body = '{}'"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            reopened._db.execute(statement)


def test_mcp_server_exposes_the_tools_without_scope_arguments(make):
    async def check():
        async with Client(build_server(make())) as client:
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == {t.value for t in ToolName}
            for tool in tools:
                assert not {"tenant_id", "case_id", "user_id"} & set(
                    tool.input_schema.get("properties", {})
                )
            result = await client.call_tool("get_vendor_profile", {})
            assert result.structured_content["status"] == "OK"

    asyncio.run(check())
