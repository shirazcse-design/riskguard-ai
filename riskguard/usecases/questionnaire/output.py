"""What the UC6 agent returns. Untrusted until `verify_answers` accepts it."""

from __future__ import annotations

from typing import Literal

from riskguard.schemas.common import StrictModel


class SourceQuote(StrictModel):
    source_id: str
    quote: str


class AnswerDraft(StrictModel):
    question_id: str
    status: Literal["ANSWERED", "NEEDS_INPUT"]
    answer: str
    citations: list[SourceQuote]
    follow_up_question: str


class QuestionnaireOutput(StrictModel):
    answers: list[AnswerDraft]
