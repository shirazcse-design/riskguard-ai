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
from riskguard.usecases.assessment.output import AssessmentOutput
from riskguard.usecases.questionnaire.output import QuestionnaireOutput
from riskguard.usecases.remediation.output import PlanOutput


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

SPECS: dict[str, AgentSpec] = {s.name: s for s in (UC1_ASSESSOR, UC5_PLANNER, UC6_ANSWERER)}
