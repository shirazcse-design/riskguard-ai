"""Finding classification from one audit sentence: keyword rules, two ML arms and a small LLM.

Offline arms are free. `embedding_vectors` and `llm_predictions` are paid.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import Pipeline, make_pipeline

from riskguard.config import REPO_ROOT
from riskguard.providers.base import ChatModel, ModelRequest, user_message
from riskguard.providers.structured import complete_structured
from riskguard.schemas.common import StrictModel
from riskguard.schemas.risk import FindingStatus

PROMPT_VERSION = "classify_finding.v1"
LABELS = [s.value for s in FindingStatus]
EFFECTIVE, GAP, UNCLEAR = LABELS
ALPHAS = (3.0, 1.0, 0.3, 0.1)  # regularization strengths tried in cross-validation

_UNCLEAR = re.compile(
    r"\b(plan(s|ned)?|intends?|will be|roadmap|under negotiation"
    r"|being (reviewed|evaluated|rewritten)|not (been )?(available|received|tested)"
    r"|out(side)? (of )?(the )?scope|excluded|states?|stated|believes?|draft|template"
    r"|blank|seriously|industry-standard|on request)\b",
    re.IGNORECASE,
)
_GAP = re.compile(
    r"\b(no|not|never|without|expired|failed|former employees|shared|clear text|plain|unread"
    r"|omitted|overwritten|corrupted|exempts?|stopped|abandoned|retired|prohibits?|only one)\b",
    re.IGNORECASE,
)
_EFFECTIVE = re.compile(
    r"\b(all|every|each|complete(d)?|matched|verified|succeeded|protected|rejected|refused"
    r"|on schedule|on file|within|met|tested|current)\b",
    re.IGNORECASE,
)


def keyword_rules(text: str) -> str:
    """Unclear beats gap beats effective; no cue at all means unclear."""
    for pattern, label in ((_UNCLEAR, UNCLEAR), (_GAP, GAP), (_EFFECTIVE, EFFECTIVE)):
        if pattern.search(text):
            return label
    return UNCLEAR


def _best_alpha(build, x: Any, y: Sequence[str]) -> float:
    folds = StratifiedKFold(5, shuffle=True, random_state=0)
    return max(
        ALPHAS, key=lambda a: cross_val_score(build(a), x, y, cv=folds, scoring="f1_macro").mean()
    )


def fit_tfidf(texts: Sequence[str], labels: Sequence[str]) -> Pipeline:
    def build(alpha: float) -> Pipeline:
        return make_pipeline(
            TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True),
            LogisticRegression(alpha=alpha, max_iter=2000),
        )

    x = list(texts)
    return build(_best_alpha(build, x, labels)).fit(x, labels)


def fit_embedding(vectors: Sequence[Sequence[float]], labels: Sequence[str]) -> LogisticRegression:
    def build(alpha: float) -> LogisticRegression:
        return LogisticRegression(alpha=alpha, max_iter=2000)

    x = np.asarray(vectors)
    return build(_best_alpha(build, x, labels)).fit(x, labels)


class SentenceLabel(StrictModel):
    status: FindingStatus


def classification_request(text: str) -> ModelRequest:
    prompt = (REPO_ROOT / "riskguard/prompts" / f"{PROMPT_VERSION}.md").read_text()
    return ModelRequest(
        instructions=prompt,
        input_items=[user_message(f"<sentence>\n{text}\n</sentence>")],
        max_output_tokens=512,
        reasoning_effort="low",
        purpose="uc2.classify_finding",
        prompt_version=PROMPT_VERSION,
    )


def llm_predictions(model: ChatModel, texts: Sequence[str]) -> list[dict[str, Any]]:
    """PAID with a Foundry model. A failed item is recorded as an error, never dropped."""

    def one(text: str) -> dict[str, Any]:
        try:
            output, turns = complete_structured(model, classification_request(text), SentenceLabel)
        except Exception as exc:
            return {"label": None, "error": type(exc).__name__}
        return {
            "label": output.status.value,
            "tokens": sum(t.usage.total for t in turns),
            "cost_usd": sum(t.cost_usd for t in turns),
            "latency_ms": sum(t.latency_ms for t in turns),
        }

    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(one, texts))
