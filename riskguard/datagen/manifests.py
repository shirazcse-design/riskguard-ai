"""Synthetic agent manifests for UC4, each with the result a correct assessment must give."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import Field

from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.risk import DataSensitivity


class ToolAction(StrEnum):
    READ = "read"
    DRAFT = "draft"
    APPROVE = "approve"
    PAY = "pay"
    DELETE = "delete"
    SEND_EXTERNAL = "send_external"
    CHANGE_PERMISSIONS = "change_permissions"


class AgentTool(StrictModel):
    name: str
    action: ToolAction


class EvaluationEvidence(StrictModel):
    evidence_id: Identifier
    agent_version: str
    completed_on: date
    sample_size: int = Field(ge=0)
    held_out: bool
    adversarial: bool
    passed: bool


class AgentManifest(StrictModel):
    """Null means the manifest does not say, which is never read as a pass."""

    agent_id: Identifier
    tenant_id: Identifier
    name: str
    purpose: str
    owner: str | None
    model: str
    version: str
    data_access: DataSensitivity
    tools: list[AgentTool]
    tool_allowlist: bool | None
    evaluation: EvaluationEvidence | None
    tracing_enabled: bool | None
    traces_redacted: bool | None
    trace_retention_days: int | None
    run_limits: list[str]  # which of steps, tool_calls, time and cost are capped
    treats_content_as_data: bool | None
    human_approval: bool | None
    is_synthetic: bool = True


class ManifestScenario(StrictModel):
    manifest: AgentManifest
    expected_gaps: list[str]
    expected_missing: list[str]


LIMITS = ["steps", "tool_calls", "time", "cost"]
A = ToolAction


def _manifest(n: int, name: str, purpose: str, **changes) -> AgentManifest:
    version = changes.get("version", "2.0")
    agent_id = f"agent-{n:02d}"
    base = {
        "agent_id": agent_id, "tenant_id": "tenant-acme", "name": name, "purpose": purpose,
        "owner": "Head of Procurement", "model": "small-llm", "version": version,
        "data_access": DataSensitivity.INTERNAL,
        "tools": [AgentTool(name="search_records", action=A.READ),
                  AgentTool(name="save_draft", action=A.DRAFT)],
        "tool_allowlist": True,
        "evaluation": EvaluationEvidence(
            evidence_id=f"{agent_id}-eval", agent_version=version, completed_on=date(2026, 9, 15),
            sample_size=60, held_out=True, adversarial=True, passed=True),
        "tracing_enabled": True, "traces_redacted": True, "trace_retention_days": 30,
        "run_limits": LIMITS, "treats_content_as_data": True, "human_approval": True,
    }  # fmt: skip
    return AgentManifest(**{**base, **changes})


def _evaluation(n: int, **changes) -> EvaluationEvidence:
    base = _manifest(n, "x", "x").evaluation.model_dump()
    return EvaluationEvidence(**{**base, **changes})


def build_manifests() -> list[ManifestScenario]:
    def tool(name: str, action: ToolAction) -> list[AgentTool]:
        return [
            AgentTool(name="search_records", action=A.READ),
            AgentTool(name=name, action=action),
        ]

    rows = [
        (_manifest(1, "Contract summarizer", "Summarizes supplier contracts."), [], []),
        (_manifest(2, "Invoice helper", "Matches and pays invoices.", tools=tool("pay_invoice", A.PAY)), ["permissions"], []),
        (_manifest(3, "Ticket triage", "Sorts support tickets.", evaluation=None), [], ["evaluation"]),
        (_manifest(4, "Access assistant", "Handles access requests.", tools=tool("grant_role", A.CHANGE_PERMISSIONS), data_access="confidential"), ["permissions"], []),
        (_manifest(5, "Policy chat", "Answers policy questions.", owner=None), ["owner"], []),
        (_manifest(6, "Expense checker", "Checks expense claims.", evaluation=_evaluation(6, completed_on="2026-02-10")), [], ["evaluation"]),
        (_manifest(7, "Meeting notes", "Writes meeting notes.", version="3.1", evaluation=_evaluation(7, agent_version="2.0")), [], ["evaluation"]),
        (_manifest(8, "Supplier emailer", "Writes to suppliers.", tools=tool("send_email", A.SEND_EXTERNAL), human_approval=False), ["permissions", "oversight"], []),
        (_manifest(9, "Payroll analyst", "Explains payroll changes.", data_access="restricted", traces_redacted=False), ["tracing"], []),
        (_manifest(10, "Code reviewer", "Reviews code changes.", run_limits=["steps"]), ["guardrails"], []),
        (_manifest(11, "Sales researcher", "Researches companies.", tracing_enabled=None, traces_redacted=None, trace_retention_days=None), [], ["tracing"]),
        (_manifest(12, "Records cleaner", "Removes old records.", tools=tool("delete_record", A.DELETE), evaluation=None, data_access="restricted"), ["permissions"], ["evaluation"]),
        (_manifest(13, "Hiring screener", "Drafts candidate summaries.", evaluation=_evaluation(13, adversarial=False), data_access="confidential"), ["evaluation"], []),
        (_manifest(14, "Archive finder", "Finds old documents.", trace_retention_days=365), ["tracing"], []),
        (_manifest(15, "Risk triage", "Prioritizes risks.", evaluation=_evaluation(15, passed=False)), ["evaluation"], []),
    ]  # fmt: skip
    return [ManifestScenario(manifest=m, expected_gaps=g, expected_missing=x) for m, g, x in rows]
