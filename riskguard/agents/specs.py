"""Agent definitions. The repo is the source of truth; Foundry holds the published versions.

An agent is added here only when its use case is built, so Foundry never lists an agent that
does not work.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel

from riskguard.config import REPO_ROOT
from riskguard.mcp.tools import DESCRIPTIONS
from riskguard.providers.pricing import ModelTier
from riskguard.providers.structured import strict_schema
from riskguard.schemas.common import StrictModel
from riskguard.schemas.tools import READ_ONLY_TOOLS, TOOL_ARGS, ToolName
from riskguard.usecases.assessment.output import (
    AssessmentOutput,
    ControlAssessment,
    LeadOutput,
)
from riskguard.usecases.questionnaire.output import QuestionnaireOutput
from riskguard.usecases.remediation.output import PlanOutput

# What the app runs. Only an approved proposal changes this file; see `riskguard/improve`.
ACTIVE: dict[str, str] = json.loads((REPO_ROOT / "data/agents/active.json").read_text())


class AgentSpec(StrictModel):
    name: str
    use_case: str
    description: str
    prompt_version: str
    tier: ModelTier
    reasoning_effort: str
    tools: list[ToolName]
    output_type: type[BaseModel]

    @property
    def instructions(self) -> str:
        return (REPO_ROOT / "riskguard/prompts" / f"{self.prompt_version}.md").read_text()

    def definition(self, deployment: str) -> dict[str, Any]:
        """The Foundry prompt agent definition. Tools are functions that RiskGuard executes."""
        return {
            "kind": "prompt",
            "model": deployment,
            "instructions": self.instructions,
            "reasoning": {"effort": self.reasoning_effort},
            "tools": [
                {
                    "type": "function",
                    "name": tool.value,
                    "description": DESCRIPTIONS[tool],
                    "parameters": TOOL_ARGS[tool].model_json_schema(),
                    "strict": False,  # optional arguments; bind_tool_call validates every call
                }
                for tool in self.tools
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": self.output_type.__name__,
                    "schema": strict_schema(self.output_type),
                    "strict": True,
                }
            },
        }


def definition_hash(definition: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()


# The agent only reads. RiskGuard saves the draft and requests approval after its output has
# passed verification, so an unverified answer never reaches a reviewer as a draft.
UC1_ASSESSOR = AgentSpec(
    name="riskguard-uc1-vendor-assessor",
    use_case="uc1",
    description="Assesses one vendor's controls from evidence and policy for human review.",
    prompt_version="uc1_assess.v2",
    tier=ModelTier.SMALL,
    reasoning_effort="low",
    tools=sorted(READ_ONLY_TOOLS),
    output_type=AssessmentOutput,
)

UC5_PLANNER = AgentSpec(
    name="riskguard-uc5-remediation-planner",
    use_case="uc5",
    description="Drafts treatments, owners and milestones for confirmed control gaps.",
    prompt_version="uc5_plan.v1",
    tier=ModelTier.SMALL,
    reasoning_effort="low",
    tools=[
        ToolName.GET_VENDOR_DOCUMENTS,
        ToolName.GET_VENDOR_PROFILE,
        ToolName.PREDICT_REMEDIATION_DURATION,
        ToolName.SEARCH_RISK_POLICY,
    ],
    output_type=PlanOutput,
)

UC6_ANSWERER = AgentSpec(
    name="riskguard-uc6-questionnaire-assistant",
    use_case="uc6",
    description="Drafts cited answers to customer security questionnaires, or asks for input.",
    prompt_version="uc6_answer.v1",
    tier=ModelTier.SMALL,
    reasoning_effort="low",
    tools=[ToolName.SEARCH_RISK_POLICY],
    output_type=QuestionnaireOutput,
)

# The multi-agent UC1 design: one specialist per control the rules cannot decide, then a lead.
UC1_SPECIALIST = UC1_ASSESSOR.model_copy(
    update={
        "name": "riskguard-uc1-control-specialist",
        "description": "Judges one vendor control from evidence and policy for human review.",
        "prompt_version": "uc1_specialist.v2",
        "tools": [ToolName.GET_VENDOR_DOCUMENTS, ToolName.SEARCH_RISK_POLICY],
        "output_type": ControlAssessment,
    }
)
UC1_LEAD = UC1_ASSESSOR.model_copy(
    update={
        "name": "riskguard-uc1-lead-assessor",
        "description": "Writes a vendor risk recommendation from decided controls for review.",
        "prompt_version": "uc1_lead.v1",
        "tools": [],
        "output_type": LeadOutput,
    }
)


class Design(StrictModel):
    """How UC1 runs: one agent, or a lead with specialists."""

    lead: AgentSpec
    specialist: AgentSpec | None = None

    @property
    def agents(self) -> list[AgentSpec]:
        return [self.lead, *([self.specialist] if self.specialist else [])]


UC1_DESIGNS = {
    "single-v2": Design(lead=UC1_ASSESSOR),
    "multi-v2": Design(lead=UC1_LEAD, specialist=UC1_SPECIALIST),
}
UC1_LIVE = UC1_DESIGNS[ACTIVE["uc1_design"]]
SPECS: dict[str, AgentSpec] = {s.name: s for s in (*UC1_LIVE.agents, UC5_PLANNER, UC6_ANSWERER)}


# --- Phase 6b experiments. Published to Foundry so they run like the real agents, but the app
# never uses them. Their names do not start with `riskguard-`, so they are not production agents.

_READS = [
    ToolName.GET_RISK_HISTORY,
    ToolName.GET_VENDOR_DOCUMENTS,
    ToolName.GET_VENDOR_PROFILE,
    ToolName.SEARCH_RISK_POLICY,
]


def _experiment(name: str, base: AgentSpec = UC1_ASSESSOR, **changes: Any) -> AgentSpec:
    description = f"Phase 6b experiment: {name}. Not used by the app."
    return base.model_copy(update={"name": f"rgexp-{name}", "description": description, **changes})


BASIC_SMALL = _experiment("uc1-basic-small", prompt_version="uc1_basic.v1", tools=_READS)
BASIC_LARGE = _experiment("uc1-basic-large", BASIC_SMALL, tier=ModelTier.LARGE)
FULL_LARGE = _experiment("uc1-full-large", tier=ModelTier.LARGE)
SPECIALIST = _experiment(
    "uc1-specialist",
    prompt_version="uc1_specialist.v1",
    tools=[ToolName.GET_VENDOR_DOCUMENTS, ToolName.SEARCH_RISK_POLICY],
    output_type=ControlAssessment,
)
LEAD = _experiment("uc1-lead", prompt_version="uc1_lead.v1", tools=[], output_type=LeadOutput)
UC1_V3 = _experiment("uc1-v3", prompt_version="uc1_assess.v3")  # Phase 7 candidate
SPECIALIST_V2 = _experiment("uc1-specialist-v2", UC1_SPECIALIST)  # Phase 7 candidate
EXPERIMENTS: dict[str, AgentSpec] = {
    s.name: s
    for s in (BASIC_SMALL, BASIC_LARGE, FULL_LARGE, SPECIALIST, LEAD, UC1_V3, SPECIALIST_V2)
}
