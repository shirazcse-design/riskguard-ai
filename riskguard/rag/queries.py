"""50 benchmark queries over the approved corpus: 40 answerable, 10 not.

`keyword` queries reuse the document's words; `paraphrase` queries avoid them. Unanswerable ones
include topics found only in superseded, draft or other-tenant documents. Written before any
retrieval run.
"""

from __future__ import annotations

from typing import Literal

from riskguard.evals.splits import stratified_split
from riskguard.schemas.common import StrictModel
from riskguard.schemas.evaluation import DatasetSplit

# text, relevant "document#section" values
KEYWORD = [
    ("How long is independent evidence valid?", ["tprm-standard-v3#3"]),
    ("What happens when two sources of conflicting evidence disagree?", ["tprm-standard-v3#5"]),
    ("How often are Critical vendors reassessed?", ["tprm-standard-v3#6"]),
    ("Who may decide High and Critical assessments?", ["tprm-standard-v3#7", "risk-acceptance#2"]),
    ("Is multi-factor authentication required for privileged accounts?", ["control-requirements#1"]),
    ("What is the minimum TLS version for data in transit?", ["control-requirements#2"]),
    ("How quickly must customers be notified of security incidents?", ["control-requirements#3"]),
    ("What recovery time objective is required?", ["control-requirements#4"]),
    ("How much notice do customers get of new subprocessors?", ["control-requirements#5", "acme-security-overview#5"]),
    ("What rating applies to restricted data with an encryption gap?", ["risk-appetite#2"]),
    ("What is the maximum acceptance period for a High risk?", ["risk-acceptance#3"]),
    ("What are the remediation deadlines for Critical vendors?", ["remediation-standard#2"]),
    ("What must a remediation plan contain?", ["remediation-standard#3"]),
    ("Which treatment options exist for a finding?", ["remediation-standard#1"]),
    ("What does an agent manifest list?", ["ai-governance-standard#1"]),
    ("When is evaluation evidence for an agent treated as missing?", ["ai-governance-standard#3"]),
    ("How long are agent traces kept?", ["ai-governance-standard#4"]),
    ("When are duplicate events treated as one event?", ["monitoring-standard#2"]),
    ("What triggers a vendor reassessment?", ["monitoring-standard#3", "tprm-standard-v3#6"]),
    ("How often does Acme perform a penetration test?", ["acme-security-overview#7"]),
]  # fmt: skip
PARAPHRASE = [
    ("Can we rely on what a supplier says about itself in a form?", ["tprm-standard-v3#3"]),
    ("The report we asked for never arrived. Do we mark the safeguard as failed?", ["tprm-standard-v3#4"]),
    ("May an analyst downgrade the rating the calculator produced?", ["tprm-standard-v3#2"]),
    ("Does this policy cover buying office chairs?", ["tprm-standard-v3#1"]),
    ("Our operations crew all log in with the same root login. Allowed?", ["control-requirements#1"]),
    ("How frequently should secret keys be replaced?", ["control-requirements#2", "acme-security-overview#2"]),
    ("Is it fine if copies of the data sit in the same building as the original?", ["control-requirements#4"]),
    ("How much supplier danger is the company willing to live with?", ["risk-appetite#1"]),
    ("Are we too dependent on one cloud company?", ["risk-appetite#4"]),
    ("Can someone sign off on their own exception request?", ["risk-acceptance#2"]),
    ("What occurs once a waiver runs out?", ["risk-acceptance#3"]),
    ("What details do I put in a request to live with a problem for now?", ["risk-acceptance#4"]),
    ("The supplier says it is fixed. Can we mark the issue as done?", ["remediation-standard#4"]),
    ("Could a bot be allowed to pay an invoice?", ["ai-governance-standard#2"]),
    ("What stops a bot from obeying text hidden in a file it reads?", ["ai-governance-standard#5"]),
    ("Who has the final say when automation changes a rating?", ["ai-governance-standard#6"]),
    ("Does odd traffic prove that a supplier has a problem?", ["monitoring-standard#3"]),
    ("How soon must someone look at a warning about our most important supplier?", ["monitoring-standard#4"]),
    ("In which countries can my records be kept, and are they erased when I leave?", ["acme-security-overview#6"]),
    ("If one site goes dark, how long until your service is back?", ["acme-security-overview#4"]),
]  # fmt: skip
UNANSWERABLE = [
    "What discount threshold does Globex use with suppliers?",
    "What is the parental leave allowance?",
    "Which vendor offers the cheapest hosting?",
    "What is the office dress code?",
    "What was Acme's revenue last year?",
    "How do I reset the coffee machine?",
    "Does Acme hold a FedRAMP High authorization?",
    "What is the travel expense limit for hotels?",
    "Who won the most recent World Cup?",
    "What is the chief executive's home address?",
]


class RagQuery(StrictModel):
    query_id: str
    split: DatasetSplit
    kind: Literal["keyword", "paraphrase", "unanswerable"]
    text: str
    relevant: list[str]


def load_queries(*, include_locked: bool = True) -> list[RagQuery]:
    rows = {
        "keyword": KEYWORD,
        "paraphrase": PARAPHRASE,
        "unanswerable": [(text, []) for text in UNANSWERABLE],
    }
    ids = {kind: [f"{kind}-{n:02d}" for n in range(len(items))] for kind, items in rows.items()}
    splits = stratified_split(ids, {20: (8, 6, 6), 10: (4, 3, 3)})
    queries = [
        RagQuery(query_id=i, split=splits[i], kind=kind, text=text, relevant=relevant)
        for kind, items in rows.items()
        for i, (text, relevant) in zip(ids[kind], items, strict=True)
    ]
    if include_locked:
        return queries
    return [q for q in queries if q.split is not DatasetSplit.LOCKED_TEST]
