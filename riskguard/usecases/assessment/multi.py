"""The multi-agent UC1 design. It runs inside `assess_vendor`, with the same checks in code."""

from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Any

from riskguard.agents.specs import AgentSpec, Design
from riskguard.harness.runner import LoopResult, run_agent
from riskguard.mcp.tools import RunSession
from riskguard.providers.base import ChatModel
from riskguard.providers.traced import TracedModel
from riskguard.rules.policy import default_policy
from riskguard.schemas.agent_state import BudgetUsage, RunBudget, StopReason
from riskguard.schemas.risk import CaseFile
from riskguard.usecases.assessment.output import (
    AssessmentOutput,
    ControlAssessment,
    LeadOutput,
    Quote,
)
from riskguard.usecases.assessment.service import Investigate, verify
from riskguard.usecases.scoring.service import ScoringResult


def specialist_budget(specialists: int) -> RunBudget:
    """Specialists share one run's limits, so the whole assessment stays within them."""
    whole, n = RunBudget(), max(1, specialists)
    return RunBudget(
        max_tool_calls=max(2, whole.max_tool_calls // n),
        max_reasoning_steps=6,
        max_seconds=whole.max_seconds - 30,  # the lead gets the rest
        max_tokens=int(whole.max_tokens * 0.8) // n,
    )


def multi_agent(
    design: Design, agent: Callable[[AgentSpec], ChatModel], session: RunSession
) -> Investigate:
    """Rules decide what they can; a specialist judges each other control; a lead sums up."""

    def investigate(
        file: CaseFile, scoring: ScoringResult, check: Callable[[AssessmentOutput], list[str]]
    ) -> LoopResult:
        lead_spec, specialist = design.lead, design.specialist
        if specialist is None:
            raise ValueError("this design has no specialist")
        models = {s.name: TracedModel(agent(s), session.tracer) for s in design.agents}
        case_id = file.case.case_id

        undecided = [c for c in scoring.controls if c.finding is None]
        share = specialist_budget(len(undecided))

        def judge(control: Any) -> LoopResult:
            requirements = "\n- ".join(
                r.text for r in default_policy().requirements[control.control_family]
            )

            def own_problems(item: ControlAssessment) -> list[str]:
                draft = AssessmentOutput(
                    summary="", controls=[item], suggested_tier=scoring.proposed_tier,
                    tier_reason="", unresolved_questions=[],
                )  # fmt: skip
                label = control.control_family.value
                if item.control is not control.control_family:
                    return [f"judge {label}, not {item.control.value}"]
                return [p for p in verify(draft, file, session) if p.startswith(label)]

            return run_agent(
                models[specialist.name], session,
                f"Case {case_id}. Judge this control: {control.control_family.value}.\n"
                f"Requirements:\n- {requirements}",
                ControlAssessment, own_problems, budget=share,
                allowed_tools=frozenset(t.value for t in specialist.tools),
                purpose="uc1.specialist", prompt_version=specialist.prompt_version,
            )  # fmt: skip

        with ThreadPoolExecutor(4) as pool:  # contexts keep the specialists in this trace
            jobs = [pool.submit(copy_context().run, judge, c) for c in undecided]
            loops = [j.result() for j in jobs]
        items = [loop.output for loop in loops if loop.output]
        for rule in scoring.controls:
            if rule.finding:
                f = rule.finding
                items.append(
                    ControlAssessment(
                        control=f.control_family, status=f.status, evidence_state=f.evidence_state,
                        citations=[
                            Quote(kind=c.kind, source_id=c.source_id, quote=c.quote)
                            for c in f.citations
                        ],
                        rationale=f.rationale, uncertainty=f.uncertainty,
                        next_action=f.next_action,
                    )
                )  # fmt: skip
        failed = next((loop for loop in loops if loop.output is None), None)
        if failed is None:
            facts = {
                "vendor": file.vendor.model_dump(
                    mode="json", exclude={"tenant_id", "is_synthetic"}
                ),
                "history": file.history.model_dump(mode="json"),
                "policy_tier": scoring.proposed_tier.value,
                "findings": [i.model_dump(mode="json") for i in items],
            }
            lead = run_agent(
                models[lead_spec.name], session,
                "Findings:\n" + json.dumps(facts, ensure_ascii=False),
                LeadOutput, lambda o: [] if 20 <= len(o.summary) <= 1500 else ["summary length"],
                budget=RunBudget(max_reasoning_steps=2, max_seconds=30), purpose="uc1.lead",
                allowed_tools=frozenset(), prompt_version=lead_spec.prompt_version,
            )  # fmt: skip
            loops.append(lead)
            failed = lead if lead.output is None else None
        output, problems = None, failed.problems if failed else []
        if failed is None:
            output = AssessmentOutput(controls=items, **loops[-1].output.model_dump())
            problems = check(output)
            output = None if problems else output
        slowest = max((loop.usage.elapsed_seconds for loop in loops[: len(undecided)]), default=0.0)
        lead_seconds = sum(loop.usage.elapsed_seconds for loop in loops[len(undecided) :])
        return LoopResult(
            stop_reason=failed.stop_reason if failed
            else StopReason.COMPLETED if output else StopReason.GUARDRAIL_DENIED,
            output=output,
            usage=BudgetUsage(
                tool_calls=sum(loop.usage.tool_calls for loop in loops),
                reasoning_steps=sum(loop.usage.reasoning_steps for loop in loops),
                elapsed_seconds=slowest + lead_seconds,
                tokens=sum(loop.usage.tokens for loop in loops),
            ),
            cost_usd=sum(loop.cost_usd for loop in loops),
            model_calls=sum(loop.model_calls for loop in loops),
            repaired=any(loop.repaired for loop in loops), problems=problems,
        )  # fmt: skip

    return investigate
