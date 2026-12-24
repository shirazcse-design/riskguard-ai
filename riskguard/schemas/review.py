"""Human review records (RG-06, RG-09), shared by every use case.

A subject is anything a human decides on: a risk assessment, remediation plan, questionnaire
response or risk acceptance. Reviewer identity is copied from trusted context, never supplied.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field, model_validator

from riskguard.schemas.common import Identifier, StrictModel, utcnow


class SubjectType(StrEnum):
    RISK_ASSESSMENT = "risk_assessment"
    AGENT_ASSESSMENT = "agent_assessment"
    REMEDIATION_PLAN = "remediation_plan"
    QUESTIONNAIRE_RESPONSE = "questionnaire_response"
    RISK_ACCEPTANCE = "risk_acceptance"


class ReviewState(StrEnum):
    DRAFT = "DRAFT"
    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    OVERRIDDEN = "OVERRIDDEN"


class ReviewAction(StrEnum):
    SUBMIT = "SUBMIT"
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    OVERRIDE = "OVERRIDE"
    RETURN_FOR_REWORK = "RETURN_FOR_REWORK"


class HumanReview(StrictModel):
    review_id: Identifier
    actor_id: Identifier
    actor_role: str
    action: ReviewAction
    from_state: ReviewState
    to_state: ReviewState
    comment: str | None = Field(default=None, max_length=2000)
    override_outcome: Identifier | None = None
    audit_event_id: Identifier
    created_at: datetime = Field(default_factory=utcnow)


class ApprovalRecord(StrictModel):
    subject_id: Identifier
    subject_type: SubjectType
    case_id: Identifier
    tenant_id: Identifier
    # The outcomes a reviewer may choose, fixed by the use case (for example the risk tiers).
    allowed_outcomes: list[Identifier] = Field(min_length=1)
    proposed_outcome: Identifier
    state: ReviewState = ReviewState.DRAFT
    final_outcome: Identifier | None = None
    history: list[HumanReview] = []

    @model_validator(mode="after")
    def _consistency(self) -> ApprovalRecord:
        for outcome in (self.proposed_outcome, self.final_outcome):
            if outcome is not None and outcome not in self.allowed_outcomes:
                raise ValueError(f"outcome {outcome} is not allowed for this subject")
        decided = self.state in (ReviewState.APPROVED, ReviewState.OVERRIDDEN)
        if decided != (self.final_outcome is not None):
            raise ValueError("final_outcome is set exactly when APPROVED or OVERRIDDEN")
        return self
