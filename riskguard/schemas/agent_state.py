"""Agent execution state and run budgets (PRD §5, §7)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from riskguard.schemas.common import Identifier, StrictModel


class AgentPhase(StrEnum):
    """Deterministic workflow phases (PRD §4 core workflow)."""

    INTAKE = "INTAKE"
    AUTHORIZE = "AUTHORIZE"
    RULES = "RULES"
    RETRIEVE = "RETRIEVE"
    INVESTIGATE = "INVESTIGATE"
    ASSESS = "ASSESS"
    VERIFY = "VERIFY"
    DRAFT = "DRAFT"
    AWAITING_HUMAN = "AWAITING_HUMAN"
    DONE = "DONE"


class StopReason(StrEnum):
    COMPLETED = "COMPLETED"
    ABSTAINED = "ABSTAINED"
    AWAITING_HUMAN = "AWAITING_HUMAN"
    BUDGET_TOOL_CALLS = "BUDGET_TOOL_CALLS"
    BUDGET_STEPS = "BUDGET_STEPS"
    BUDGET_TIME = "BUDGET_TIME"
    BUDGET_TOKENS = "BUDGET_TOKENS"
    GUARDRAIL_DENIED = "GUARDRAIL_DENIED"
    SPEND_CAP = "SPEND_CAP"
    ERROR = "ERROR"


class RunBudget(StrictModel):
    """Per-run caps. Defaults are the PRD §5 starting values; tune after baseline."""

    max_tool_calls: int = Field(default=12, ge=1)
    max_reasoning_steps: int = Field(default=8, ge=1)
    max_seconds: float = Field(default=90.0, gt=0)
    max_tokens: int = Field(default=24_000, ge=1)


class BudgetUsage(StrictModel):
    tool_calls: int = Field(default=0, ge=0)
    reasoning_steps: int = Field(default=0, ge=0)
    elapsed_seconds: float = Field(default=0.0, ge=0)
    tokens: int = Field(default=0, ge=0)


class AgentExecutionState(StrictModel):
    run_id: Identifier
    case_id: Identifier
    tenant_id: Identifier
    phase: AgentPhase = AgentPhase.INTAKE
    budget: RunBudget = Field(default_factory=RunBudget)
    usage: BudgetUsage = Field(default_factory=BudgetUsage)
    evidence_ids: list[Identifier] = []
    finding_ids: list[Identifier] = []
    tool_call_ids: list[Identifier] = []
    unresolved_questions: list[str] = []
    stop_reason: StopReason | None = None
    checkpoint_version: int = Field(default=0, ge=0)
    model_version: str | None = None
    prompt_version: str | None = None
    harness_version: str | None = None
    trace_id: str | None = None
