from __future__ import annotations

import pytest
from pydantic import ValidationError

from riskguard.config import Settings
from riskguard.guardrails.budgets import budget_stop_reason
from riskguard.schemas.agent_state import BudgetUsage, RunBudget, StopReason
from riskguard.schemas.risk import CaseScope, Finding, RiskCase, RiskTier, apply_tier_floor
from riskguard.schemas.tools import TOOL_ARGS, ToolCallArgs, ToolName, ToolResult

CITATION = {"kind": "evidence", "source_id": "ev-1", "source_version": "1", "quote": "MFA on"}


def finding(**changes):
    data = {
        "finding_id": "f-1", "case_id": "case-001", "tenant_id": "t",
        "control_family": "access_control", "status": "CONTROL_EFFECTIVE",
        "evidence_state": "SUFFICIENT", "evidence_ids": ["ev-1"], "citations": [CITATION],
        "rationale": "MFA is enforced.", "uncertainty": "LOW", "next_action": "NONE",
        "decision_path": ["rules"],
    }  # fmt: skip
    return Finding(**{**data, **changes})


def test_valid_finding():
    assert finding().status == "CONTROL_EFFECTIVE"


@pytest.mark.parametrize("state", ["MISSING", "STALE", "CONFLICTING"])
def test_weak_evidence_is_never_a_gap(state):
    with pytest.raises(ValidationError, match="requires SUFFICIENT"):
        finding(status="CONTROL_GAP", evidence_state=state)


@pytest.mark.parametrize(
    "changes",
    [
        {"citations": []},
        {"citations": [{**CITATION, "source_id": "ev-9"}]},
        {"status": "INSUFFICIENT_EVIDENCE"},
        {"status": "INSUFFICIENT_EVIDENCE", "evidence_state": "MISSING"},
        {"status": "INSUFFICIENT_EVIDENCE", "evidence_state": "CONFLICTING",
         "next_action": "INVESTIGATE_CONFLICT"},
        {"decision_path": ["small_llm"], "escalation_reason": "x"},
        {"decision_path": ["rules", "small_llm"]},
    ],
)  # fmt: skip
def test_inconsistent_findings_are_rejected(changes):
    with pytest.raises(ValidationError):
        finding(**changes)


def test_case_rejects_invalid_scope():
    for families in ([], ["access_control", "access_control"], ["made_up"]):
        with pytest.raises(ValidationError):
            CaseScope(vendor_id="v-1", control_families=families)
    with pytest.raises(ValidationError):
        RiskCase(case_id="c", tenant_id="t", title="x", requested_by="u", role="admin",
                 scope={"vendor_id": "v", "control_families": ["encryption"]})  # fmt: skip


def test_tier_floor_can_only_rise():
    assert apply_tier_floor(RiskTier.HIGH, RiskTier.LOW) is RiskTier.HIGH
    assert apply_tier_floor(RiskTier.LOW, RiskTier.CRITICAL) is RiskTier.CRITICAL


def test_every_tool_has_an_argument_schema():
    assert set(TOOL_ARGS) == set(ToolName) and len(ToolName) == 8


def test_tool_arguments_cannot_declare_scope():
    with pytest.raises(TypeError):

        class Bad(ToolCallArgs):
            tenant_id: str


def test_draft_write_requires_audit_and_idempotency():
    base = {"tool_call_id": "c", "status": "OK", "data": {}, "source_system": "s",
            "server_version": "1"}  # fmt: skip
    with pytest.raises(ValidationError):
        ToolResult(tool_name="create_risk_draft", **base)
    ToolResult(tool_name="create_risk_draft", audit_id="a", idempotency_key="k", **base)


@pytest.mark.parametrize(
    ("usage", "reason"),
    [
        ({"tool_calls": 12}, StopReason.BUDGET_TOOL_CALLS),
        ({"reasoning_steps": 8}, StopReason.BUDGET_STEPS),
        ({"elapsed_seconds": 90}, StopReason.BUDGET_TIME),
        ({"tokens": 24_000}, StopReason.BUDGET_TOKENS),
        ({"tool_calls": 11, "tokens": 23_999}, None),
    ],
)
def test_prd_run_budgets(usage, reason):
    assert budget_stop_reason(BudgetUsage(**usage), RunBudget()) is reason


def test_settings_hide_secrets_and_name_missing_keys():
    settings = Settings(_env_file=None, AZURE_OPENAI_API_KEY="super-secret-value")
    assert "super-secret-value" not in repr(settings)
    assert "AZURE_OPENAI_API_KEY" not in settings.missing_live_keys()


def test_settings_cannot_raise_the_spend_cap():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, RG_SPEND_CAP_USD=25)
