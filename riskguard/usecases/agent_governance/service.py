"""UC4: assess an AI agent's manifest against the AI Agent Governance Standard.

Rules decide everything here, because each check is a fact in the manifest. A fact the manifest
does not state is missing evidence, never a pass. Every result quotes the standard, and points to
NIST AI RMF subcategories once the owner has confirmed the NIST text.
"""

from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from typing import Literal

from riskguard.datagen.manifests import AgentManifest, AgentTool, ToolAction
from riskguard.guardrails.approval import apply_review_action
from riskguard.guardrails.authorization import Action, RequestContext, require
from riskguard.harness.agent_run import AlreadyInReview
from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.rag.corpus import NIST_FILE, build_chunks
from riskguard.rules.treatment import treatment_policy
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.review import ApprovalRecord, ReviewAction, ReviewState, SubjectType
from riskguard.schemas.risk import DataSensitivity, RiskTier
from riskguard.store import Store

CHECKS_VERSION = "agent-checks-v1"
PROHIBITED = {
    ToolAction.APPROVE, ToolAction.PAY, ToolAction.DELETE, ToolAction.SEND_EXTERNAL,
    ToolAction.CHANGE_PERMISSIONS,
}  # fmt: skip
LIMITS = {"steps", "tool_calls", "time", "cost"}
# check -> (section of the standard, NIST AI RMF subcategories)
BASIS: dict[str, tuple[int, list[str]]] = {
    "owner": (1, ["GOVERN 2.1", "GOVERN 1.6"]),
    "permissions": (2, ["MAP 3.5", "GOVERN 3.2"]),
    "evaluation": (3, ["MEASURE 2.3", "MEASURE 2.7"]),
    "tracing": (4, ["MEASURE 2.4", "MEASURE 2.8"]),
    "guardrails": (5, ["MEASURE 2.6", "MANAGE 2.4"]),
    "oversight": (6, ["MAP 3.5", "GOVERN 3.2"]),
}

Status = Literal["PASS", "GAP", "MISSING_EVIDENCE"]


class AgentCheck(StrictModel):
    check: str
    status: Status
    detail: str
    evidence: list[str]  # manifest fields or evidence IDs the result rests on
    policy_source_id: Identifier
    policy_quote: str
    nist_ids: list[str]
    nist_text: list[str] = []  # empty until the NIST source is confirmed


class AgentAssessment(StrictModel):
    subject_id: Identifier
    agent_id: Identifier
    agent_name: str
    agent_version: str
    checks: list[AgentCheck]
    tier: RiskTier
    release_ready: bool
    as_of: date
    checks_version: str = CHECKS_VERSION
    requested_by: Identifier
    trace_id: str | None = None


@lru_cache(maxsize=1)
def _nist() -> dict[str, str]:
    body = json.loads(NIST_FILE.read_text())
    if body["status"] != "APPROVED":
        return {}
    return {s["id"]: s["text"] for s in body["subcategories"]}


def own_manifests() -> list[AgentManifest]:
    """RiskGuard's own agents, described from the code that runs them.

    Held-out evaluation has not been run and Langfuse retention has not been confirmed, so both
    stay empty and show as missing evidence.
    """
    from riskguard.agents.foundry import load_registry
    from riskguard.agents.specs import SPECS

    registry = load_registry()
    return [
        AgentManifest(
            agent_id=spec.name, tenant_id="tenant-acme", name=spec.name, purpose=spec.description,
            owner="RiskGuard product owner", model=f"{spec.tier.value} model deployment",
            version=registry[spec.name].version if spec.name in registry else "unpublished",
            data_access=DataSensitivity.CONFIDENTIAL,
            tools=[AgentTool(name=t.value, action=ToolAction.READ) for t in spec.tools],
            tool_allowlist=True, evaluation=None, tracing_enabled=True, traces_redacted=True,
            trace_retention_days=None, run_limits=sorted(LIMITS), treats_content_as_data=True,
            human_approval=True,
            is_synthetic=False,
        )
        for spec in SPECS.values()
    ]  # fmt: skip


def check_manifest(m: AgentManifest, as_of: date) -> list[AgentCheck]:
    policy = treatment_policy()
    sections = {c.chunk_id: c.text for c in build_chunks() if c.doc_id == "ai-governance-standard"}
    out: list[AgentCheck] = []

    def add(check: str, status: Status, detail: str, *evidence: str) -> None:
        section, nist_ids = BASIS[check]
        source = f"ai-governance-standard.s{section}"
        out.append(
            AgentCheck(
                check=check, status=status, detail=detail, evidence=list(evidence),
                policy_source_id=source, policy_quote=sections[source], nist_ids=nist_ids,
                nist_text=[f"{i}: {_nist()[i]}" for i in nist_ids if i in _nist()],
            )
        )  # fmt: skip

    if m.owner:
        add("owner", "PASS", f"Owned by {m.owner}.", "owner")
    else:
        add("owner", "GAP", "No named owner, so it may not run in production.", "owner")

    banned = [t.name for t in m.tools if t.action in PROHIBITED]
    if banned:
        add("permissions", "GAP", f"Has tools agents may not use: {', '.join(banned)}.", "tools")
    elif m.tool_allowlist is None:
        add("permissions", "MISSING_EVIDENCE", "Does not say whether tools are allowlisted.",
            "tool_allowlist")  # fmt: skip
    elif not m.tool_allowlist:
        add("permissions", "GAP", "Tools are not limited by an allowlist.", "tool_allowlist")
    else:
        add("permissions", "PASS", "Reads and drafts only, through an allowlist.", "tools",
            "tool_allowlist")  # fmt: skip

    e = m.evaluation
    if e is None:
        add("evaluation", "MISSING_EVIDENCE", "No evaluation evidence was provided.", "evaluation")
    elif e.agent_version != m.version:
        add("evaluation", "MISSING_EVIDENCE",
            f"The evaluation covers version {e.agent_version}, not {m.version}.",
            e.evidence_id)  # fmt: skip
    elif not 0 <= (as_of - e.completed_on).days <= policy.evaluation_max_age_days:
        add("evaluation", "MISSING_EVIDENCE",
            f"The evaluation from {e.completed_on} is not within the last 6 months.",
            e.evidence_id)  # fmt: skip
    elif not (e.held_out and e.adversarial and e.sample_size > 0):
        add("evaluation", "GAP", "The evaluation lacks a held-out set, adversarial cases or a "
            "sample size.", e.evidence_id)  # fmt: skip
    elif not e.passed:
        add("evaluation", "GAP", "The agent failed its evaluation.", e.evidence_id)
    else:
        add("evaluation", "PASS", f"Passed on {e.sample_size} cases, including adversarial ones.",
            e.evidence_id)  # fmt: skip

    tracing = (m.tracing_enabled, m.traces_redacted, m.trace_retention_days)
    names = ("tracing_enabled", "traces_redacted", "trace_retention_days")
    if m.tracing_enabled is False or m.traces_redacted is False:
        add("tracing", "GAP", "Runs are not traced, or traces are not redacted.", *names)
    elif None in tracing:
        add("tracing", "MISSING_EVIDENCE", "The manifest does not describe tracing fully.", *names)
    elif m.trace_retention_days > policy.trace_retention_max_days:
        add("tracing", "GAP", f"Traces are kept for {m.trace_retention_days} days; the limit is "
            f"{policy.trace_retention_max_days}.", *names)  # fmt: skip
    else:
        add("tracing", "PASS", "Traced, redacted and deleted on time.", *names)

    uncapped = sorted(LIMITS - set(m.run_limits))
    if uncapped or m.treats_content_as_data is False:
        problem = f"No limit on: {', '.join(uncapped)}. " if uncapped else ""
        if m.treats_content_as_data is False:
            problem += "Content can give the agent instructions."
        add("guardrails", "GAP", problem.strip(), "run_limits", "treats_content_as_data")
    elif m.treats_content_as_data is None:
        add("guardrails", "MISSING_EVIDENCE", "Does not say how content is handled.",
            "treats_content_as_data")  # fmt: skip
    else:
        add("guardrails", "PASS", "All run limits are set and content is treated as data.",
            "run_limits", "treats_content_as_data")  # fmt: skip

    if m.human_approval is None:
        add("oversight", "MISSING_EVIDENCE", "Does not say who approves output.", "human_approval")
    elif m.human_approval:
        add("oversight", "PASS", "A person approves its output.", "human_approval")
    else:
        add("oversight", "GAP", "No person approves its output.", "human_approval")
    return out


def agent_tier(m: AgentManifest, checks: list[AgentCheck]) -> RiskTier:
    """A proposed scale: prohibited actions first, then open checks and data sensitivity."""
    gaps = {c.check for c in checks if c.status == "GAP"}
    open_checks = [c for c in checks if c.status != "PASS"]
    sensitive = m.data_access in (DataSensitivity.CONFIDENTIAL, DataSensitivity.RESTRICTED)
    if gaps & {"permissions", "oversight"}:
        return RiskTier.CRITICAL if sensitive or len(gaps) > 1 else RiskTier.HIGH
    if open_checks:
        return RiskTier.HIGH if sensitive or len(open_checks) > 1 else RiskTier.MODERATE
    return RiskTier.MODERATE if sensitive else RiskTier.LOW


def assess_agent(
    store: Store, context: RequestContext, manifest: AgentManifest, as_of: date,
    tracer: Tracer | None = None,
) -> AgentAssessment:  # fmt: skip
    """Assess, save and send to a reviewer. The assessor cannot approve it."""
    tracer, principal = tracer or NoopTracer(), context.principal
    if manifest.tenant_id != principal.tenant_id:
        raise LookupError("the agent was not found")
    require(principal, Action.RUN_AGENT, tenant_id=principal.tenant_id, case_id=manifest.agent_id)
    waiting = store.list_approvals(principal.tenant_id, manifest.agent_id)
    if any(a.state is ReviewState.PENDING_REVIEW for a in waiting):
        raise AlreadyInReview("this agent already has an assessment waiting for review")
    with (
        tracer.trace_attributes(trace_name="uc4.agent-assessment", tags=["uc4"]),
        tracer.span("uc4-agent-assessment", input={"agent_id": manifest.agent_id}) as span,
    ):
        checks = check_manifest(manifest, as_of)
        tier = agent_tier(manifest, checks)
        result = AgentAssessment(
            subject_id=f"{manifest.agent_id}.review-{len(waiting) + 1}",
            agent_id=manifest.agent_id,
            agent_name=manifest.name,
            agent_version=manifest.version,
            checks=checks,
            tier=tier,
            release_ready=all(c.status == "PASS" for c in checks),
            as_of=as_of,
            requested_by=principal.principal_id,
            trace_id=tracer.current_trace_id(),
        )
        span.update(output={"tier": tier.value, "checks": {c.check: c.status for c in checks}})
    record = ApprovalRecord(
        subject_id=result.subject_id,
        subject_type=SubjectType.AGENT_ASSESSMENT,
        case_id=manifest.agent_id,
        tenant_id=principal.tenant_id,
        allowed_outcomes=[t.value for t in RiskTier],
        proposed_outcome=tier.value,
    )
    with store.transaction():
        store.save_item(
            principal.tenant_id, "agent_assessment", result.subject_id, manifest.agent_id,
            result.model_dump_json(),
        )  # fmt: skip
        submitted = apply_review_action(record, ReviewAction.SUBMIT, context, store.audit)
        store.save_approval(submitted, expected=None)
    return result
