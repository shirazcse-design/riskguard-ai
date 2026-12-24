"""Deterministic control assessment (RG-02): decide what facts can decide, escalate the rest.

A vendor's own questionnaire is a claim, not proof, so a conclusion needs current independent
evidence. Evidence attributes are untrusted: facts are type-checked and each must be backed by
a verbatim line of the document, otherwise the finding is escalated for semantic review.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from riskguard.rules.policy import RiskPolicy, default_policy
from riskguard.schemas.common import StrictModel
from riskguard.schemas.risk import (
    Citation,
    ControlFamily,
    EvidenceRecord,
    EvidenceState,
    EvidenceType,
    Finding,
    FindingStatus,
    NextAction,
    RiskCase,
    Uncertainty,
)


class RuleOutcome(StrictModel):
    """Either a finding, or the reason the rules cannot decide."""

    control_family: ControlFamily
    finding: Finding | None = None
    escalation_reason: str | None = None
    evidence_ids: list[str] = []

    @property
    def status(self) -> FindingStatus:
        """Undecided controls count as unresolved evidence when scoring."""
        return self.finding.status if self.finding else FindingStatus.INSUFFICIENT_EVIDENCE


class _Read(StrictModel):
    evidence: EvidenceRecord
    passed: bool | None  # None: not every required fact is usable
    citations: list[Citation] = []
    failures: list[str] = []


def _read(record: EvidenceRecord, family: ControlFamily, policy: RiskPolicy) -> _Read:
    facts = record.attributes.get("facts")
    quotes = record.attributes.get("quotes")
    if not isinstance(facts, dict) or not isinstance(quotes, dict):
        return _Read(evidence=record, passed=None)
    citations, failures = [], []
    for requirement in policy.requirements[family]:
        result = requirement.check(facts.get(requirement.fact))
        quote = quotes.get(requirement.fact)
        if result is None or not isinstance(quote, str) or not quote.strip():
            return _Read(evidence=record, passed=None)
        if quote not in record.content:
            return _Read(evidence=record, passed=None)
        citation = Citation(
            kind="evidence",
            source_id=record.evidence_id,
            source_version=record.source_version,
            locator=requirement.fact,
            quote=quote,
        )
        if result:
            citations.append(citation)
        else:
            citations.insert(0, citation)
            failures.append(requirement.text)
    return _Read(evidence=record, passed=not failures, citations=citations, failures=failures)


def assess_control(
    case: RiskCase,
    family: ControlFamily,
    evidence: Sequence[EvidenceRecord],
    as_of: datetime,
    policy: RiskPolicy | None = None,
) -> RuleOutcome:
    policy = policy or default_policy()
    records = [
        e
        for e in evidence
        if e.tenant_id == case.tenant_id
        and e.case_id == case.case_id
        and e.vendor_id == case.scope.vendor_id
        and family in e.control_families
        and e.observed_at <= as_of
    ]
    current = [e for e in records if not e.is_stale(as_of)]
    independent = [e for e in current if e.evidence_type in policy.independent_evidence_types]
    claims = [e for e in current if e.evidence_type is EvidenceType.QUESTIONNAIRE]
    ids = [e.evidence_id for e in records]

    def finding(status, state, rationale, action, uncertainty, reads=()) -> RuleOutcome:
        return RuleOutcome(
            control_family=family,
            evidence_ids=ids,
            finding=Finding(
                finding_id=f"{case.case_id}.{family.value}",
                case_id=case.case_id,
                tenant_id=case.tenant_id,
                control_family=family,
                status=status,
                evidence_state=state,
                evidence_ids=ids,
                citations=[c for r in reads for c in r.citations],
                rationale=rationale,
                uncertainty=uncertainty,
                next_action=action,
                decision_path=["rules"],
                created_at=as_of,
            ),
        )

    if not independent:
        expired = [
            e
            for e in records
            if e.evidence_type in policy.independent_evidence_types and e.is_stale(as_of)
        ]
        if expired:
            return finding(
                FindingStatus.INSUFFICIENT_EVIDENCE,
                EvidenceState.STALE,
                "The only independent evidence for this control has expired.",
                NextAction.REFRESH_EVIDENCE,
                Uncertainty.HIGH,
            )
        return finding(
            FindingStatus.INSUFFICIENT_EVIDENCE,
            EvidenceState.MISSING,
            "No current independent evidence covers this control.",
            NextAction.REQUEST_EVIDENCE,
            Uncertainty.HIGH,
        )

    reads = [_read(e, family, policy) for e in independent]
    claim_reads = [_read(e, family, policy) for e in claims]
    if any(r.passed is None for r in [*reads, *claim_reads]):
        return RuleOutcome(
            control_family=family,
            escalation_reason="Evidence states the control in prose; facts need semantic review.",
            evidence_ids=ids,
        )
    if len({r.passed for r in [*reads, *claim_reads]}) > 1:
        return finding(
            FindingStatus.INSUFFICIENT_EVIDENCE,
            EvidenceState.CONFLICTING,
            "Current sources disagree about whether this control meets policy.",
            NextAction.INVESTIGATE_CONFLICT,
            Uncertainty.HIGH,
            [*reads, *claim_reads],
        )
    if reads[0].passed:
        return finding(
            FindingStatus.CONTROL_EFFECTIVE,
            EvidenceState.SUFFICIENT,
            "Current independent evidence meets every policy requirement for this control.",
            NextAction.NONE,
            Uncertainty.LOW,
            reads,
        )
    failures = sorted({f for r in reads for f in r.failures})
    return finding(
        FindingStatus.CONTROL_GAP,
        EvidenceState.SUFFICIENT,
        "Independent evidence shows unmet policy requirements: " + " ".join(failures),
        NextAction.PLAN_REMEDIATION,
        Uncertainty.LOW,
        reads,
    )
