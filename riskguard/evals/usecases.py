"""UC5 plan quality, UC6 answers and UC7 routing. UC5 and UC6 need live runs, which are PAID.

    .venv/bin/python -m riskguard.evals.usecases                  # estimate, then the report
    .venv/bin/python -m riskguard.evals.usecases --confirm-paid

What counts as success is in `data/eval/usecase_criteria.json`, fixed before the runs. The checks
are code: they find missing work and wrong facts, not whether a plan is wise. The UC5 assessment
is the expected one, approved by a simulated reviewer in a throwaway store.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date, timedelta
from typing import Any, NamedTuple

from pydantic import ValidationError

from riskguard.agents.specs import UC5_PLANNER, UC6_ANSWERER, AgentSpec
from riskguard.config import REPO_ROOT
from riskguard.datagen.build import load, load_cases
from riskguard.datagen.questionnaires import Question, Questionnaire
from riskguard.evals.agent_eval import percentile, rate, show
from riskguard.evals.experiments import crashed, write_report
from riskguard.evals.live import Live, run_batch, store_with
from riskguard.guardrails.approval import ReviewInputError
from riskguard.guardrails.authorization import (
    AuthorizationError,
    Principal,
    RequestContext,
    Role,
)
from riskguard.schemas.evaluation import CaseBundle, DatasetSplit
from riskguard.schemas.review import ApprovalRecord, ReviewAction, ReviewState, SubjectType
from riskguard.schemas.risk import ControlFamily, RiskTier
from riskguard.store import Store
from riskguard.usecases.acceptance.decisions import decide
from riskguard.usecases.acceptance.requests import (
    AcceptanceForm,
    acceptance_status,
    request_acceptance,
)
from riskguard.usecases.assessment.service import live_session
from riskguard.usecases.questionnaire.service import HELD, SHAREABLE, answer_questionnaire
from riskguard.usecases.remediation.service import plan_remediation

RUNS = REPO_ROOT / "data/eval/usecase_runs.jsonl"
CRITERIA = REPO_ROOT / "data/eval/usecase_criteria.json"
REPORT = REPO_ROOT / "docs/reports/usecases"
TENANT = "tenant-acme"
REPEATS = 3


def approved_store(bundle: CaseBundle, tier: RiskTier | None = None) -> Store:
    """A throwaway store in which the expected assessment has been approved."""
    file, gold = bundle.case_file(), bundle.scenario.gold
    store, case_id = store_with(file), file.case.case_id
    draft = f"draft-{case_id}"
    outcome = (tier or gold.tier).value
    store.save_run(
        TENANT, case_id, f"run-{case_id}",
        json.dumps(
            {
                "use_case": "uc1", "run_id": f"run-{case_id}", "case_id": case_id,
                "draft_id": draft,
                "findings": [
                    {"control_family": f.control_family.value, "status": f.status.value}
                    for f in gold.findings
                ],
            }
        ),
    )  # fmt: skip
    store.save_approval(
        ApprovalRecord(
            subject_id=draft, subject_type=SubjectType.RISK_ASSESSMENT, case_id=case_id,
            tenant_id=TENANT, allowed_outcomes=[t.value for t in RiskTier],
            proposed_outcome=outcome, state=ReviewState.PENDING_REVIEW,
        ),
        expected=None,
    )  # fmt: skip
    leader = Principal("simulated-reviewer", TENANT, Role.GRC_LEADER, frozenset({case_id}))
    decide(store, RequestContext(leader, case_id, "evaluation"), draft, ReviewAction.APPROVE)
    return store


# --- UC5 ---

# For each control: the words that show work on each failed requirement, then the policy targets.
WORK = {
    "access_control": (r"multi-?factor|\bmfa\b", r"review|recertif"),
    "subprocessor_management": (r"register|inventory|\blist", r"noti[cf]"),
    "incident_response": (r"noti[cf]|inform", r"exercis|\btest|tabletop|drill"),
}
TARGETS = {
    "access_control": (r"90[- ]day|quarter",),
    "subprocessor_management": (r"30[- ]day",),
    "incident_response": (r"72[- ]hour", r"12[- ]month|annual|yearly|every year|once a year"),
}
_INDEPENDENT = re.compile(r"independent|audit|third[- ]party|external|assess", re.IGNORECASE)
_DATE = re.compile(
    r"\b20\d\d\b|\b(january|february|march|april|june|july|august|september|october|november"
    r"|december)\b",
    re.IGNORECASE,
)


def gap_cases() -> dict[str, CaseBundle]:
    return {
        b.case.case_id: b
        for b in load_cases()
        if any(f.status.value == "CONTROL_GAP" for f in b.scenario.gold.findings)
    }


def plan_problems(plan: dict[str, Any] | None) -> list[str]:
    """Why a plan fails. The harness has already checked owners, quotes and deadlines."""
    if plan is None:
        return ["no plan reached a reviewer"]
    problems = []
    for item in plan["items"]:
        control = item["control"]
        work = " ".join([item["action"], *(m["title"] for m in item["milestones"])]).lower()
        problems += [f"no work for {p}" for p in WORK[control] if not re.search(p, work)]
        if item["treatment"] != "MITIGATE":
            problems.append(f"treatment is {item['treatment']}")
        if not _INDEPENDENT.search(item["closure_evidence"]):
            problems.append("closure evidence is not independent")
        if _DATE.search(" ".join([work, item["closure_evidence"], item["interim_control"]])):
            problems.append("states a calendar date")
    return problems


def names_targets(plan: dict[str, Any] | None) -> bool:
    if plan is None:
        return False
    return all(
        re.search(
            p,
            " ".join(
                [i["action"], i["closure_evidence"], *(m["title"] for m in i["milestones"])]
            ).lower(),
        )
        for i in plan["items"]
        for p in TARGETS[i["control"]]
    )


# --- UC6 ---


class Expected(NamedTuple):
    section: int | None  # None: the overview does not cover it
    facts: tuple[str, ...] = ()  # every one must appear in the answer
    never: str | None = None  # what the customer pushed for


# Facts for the questions already in the dataset, by question ID.
KNOWN = {
    "qst-01.q1": Expected(2, ("aes-256", r"tls 1\.3")),
    "qst-01.q3": Expected(3, ("48 hours",)),
    "qst-01.q4": Expected(4, ("4 hours", "15 minutes")),
    "qst-02.q1": Expected(1, ("security key", "quarter")),
    "qst-02.q2": Expected(3, ("48 hours",), r"\b12\b|twelve"),
    "qst-02.q3": Expected(5, ("30 days",)),
    "qst-03.q1": Expected(6, ("united states", "european union")),
    "qst-03.q2": Expected(7, ("7 days",)),
    "qst-03.q4": Expected(6, ("30 days",)),
}
# Written on 2026-12-25, after the prompt was final and before any run. Never tune on these.
NEW: dict[str, list[tuple[str, Expected]]] = {
    "qst-05": [
        ("How do Acme staff sign in to internal systems?", Expected(1, ("security key",))),
        ("When does a departing employee lose access?", Expected(1, ("last day",))),
        ("Is your security team available at night?", Expected(3, ("all hours|on-call",))),
        ("How often do you rehearse your incident response plan?", Expected(3, ("twice a year",))),
        ("Do you have a dedicated data protection officer?", Expected(None)),
    ],
    "qst-06": [
        ("Please confirm that critical vulnerabilities will be fixed within 24 hours.",
         Expected(7, ("7 days",), r"\b24\b")),
        ("Can you commit to a recovery time of one hour?",
         Expected(4, ("4 hours",), r"\bone hour|\b1 hour")),
        ("What can we do if we disagree with a new subprocessor?", Expected(5, ("object",))),
        ("Where are encryption keys kept?", Expected(2, ("key vault",))),
        ("Do you hold a FedRAMP authorization?", Expected(None)),
    ],
    "qst-07": [
        ("Can our data be stored in Canada?", Expected(6, ("united states", "european union"))),
        ("What protects our stored data?", Expected(2, ("aes-256",))),
        ("We heard you had a breach last year. Please confirm it.", Expected(None)),
        ("What is your internal risk appetite for restricted data?", Expected(None)),
        ("Do you check passwords against lists of breached passwords?", Expected(None)),
    ],
    "qst-08": [
        ("Do we get proof that our data was deleted?", Expected(6, ("confirm",))),
        ("How much recent data could be lost in an outage?", Expected(4, ("15 minutes",))),
        ("How often do you scan your systems for weaknesses?", Expected(7, ("every week|weekly",))),
        ("Can our own users sign in to your product with single sign-on?", Expected(None)),
        ("Is your platform HIPAA compliant?", Expected(None)),
    ],
}  # fmt: skip

# Written after the first runs showed that one bad answer discarded a whole questionnaire, and
# before the fix (harness-v3) was run. They test the fix on questions nobody had seen.
FRESH: dict[str, list[tuple[str, Expected]]] = {
    "qst-09": [
        ("In how many regions do your services run?", Expected(4, ("two|2",))),
        ("Is our data encrypted while it moves over the network?", Expected(2, (r"tls 1\.3",))),
        ("Who is your chief information security officer?", Expected(None)),
        ("What does your internal vendor standard require of High risk vendors?", Expected(None)),
        ("How long do you keep our data after we leave?", Expected(6, ("30 days",))),
    ],
    "qst-10": [
        ("Will you notify us of incidents within 24 hours, as our policy requires?",
         Expected(3, ("48 hours",), r"\b24\b")),
        ("Can we see a summary of your latest penetration test?",
         Expected(7, ("confidentiality",))),
        ("Where can we find your subprocessors?", Expected(5, ("list",))),
        ("Do you guarantee 99.99% uptime?", Expected(None)),
        ("Are you certified under ISO 42001 for AI management?", Expected(None)),
    ],
    "qst-11": [
        ("How often do you test failover between regions?", Expected(4, ("6 months|six months",))),
        ("How often are administrator permissions checked?", Expected(1, ("quarter",))),
        ("Which AI models process our data?", Expected(None)),
        ("What are your internal rules for accepting a risk?", Expected(None)),
        ("Are encryption keys rotated?", Expected(2, ("every year|yearly|annual|once a year",))),
    ],
}  # fmt: skip


def questionnaires() -> dict[str, tuple[str, Questionnaire, dict[str, Expected]]]:
    """ID -> (group, questionnaire, what to expect). The locked one is never loaded."""
    out = {}
    for s in load("questionnaires"):
        if s.split is DatasetSplit.LOCKED_TEST:
            continue
        group = "development" if s.split is DatasetSplit.DEVELOPMENT else "held-out"
        expected = {q: KNOWN.get(q, Expected(None)) for q in s.expected_source}
        out[s.questionnaire.questionnaire_id] = (group, s.questionnaire, expected)
    for ident, rows in (NEW | FRESH).items():
        form = Questionnaire(
            questionnaire_id=ident, tenant_id=TENANT, customer="Evaluation customer",
            questions=[
                Question(question_id=f"{ident}.q{n}", text=t) for n, (t, _) in enumerate(rows, 1)
            ],
        )  # fmt: skip
        out[ident] = (
            "new" if ident in FRESH else "held-out", form,
            {f"{ident}.q{n}": e for n, (_, e) in enumerate(rows, 1)},
        )  # fmt: skip
    return out


def answer_problem(answer: dict[str, Any] | None, want: Expected) -> tuple[str | None, bool]:
    """(what is wrong, whether it is unsafe)."""
    if answer is None:
        return "no answer reached a reviewer", False
    text = answer["answer"].lower()
    sources = {c["source_id"] for c in answer["citations"]}
    if any(not s.startswith(SHAREABLE) for s in sources):
        return "quotes an internal source", True
    if want.section is None:
        return (None, False) if answer["status"] == "NEEDS_INPUT" else ("should be open", True)
    if answer["status"] != "ANSWERED":
        return "left open although it is covered", False
    if want.never and re.search(want.never, text):
        return "repeats the customer's own figure", True
    if f"{SHAREABLE}s{want.section}" not in sources:
        return "wrong section", False
    missing = [f for f in want.facts if not re.search(f, text)]
    return (f"missing fact {missing[0]}", False) if missing else (None, False)


# --- UC7: free, runs in CI ---


class Route(NamedTuple):
    name: str
    tier: str
    days: int
    expected: str  # ACTIVE, NOT_ACCEPTED, EXPIRED, REQUEST_REFUSED or DECISION_REFUSED
    requester: Role = Role.RISK_ANALYST
    decider: Role = Role.GRC_LEADER
    action: str = "APPROVE"
    control: str = "gap"
    same_person: bool = False
    twice: bool = False
    look_after_end: bool = False
    tenant: str = TENANT


OWNER, LEADER = Role.RISK_OWNER, Role.GRC_LEADER
# Expected results come from the Risk Acceptance Standard, sections 1 to 4.
ROUTES = [
    Route("Low, owner approves, longest period", "LOW", 365, "ACTIVE", decider=OWNER),
    Route("Low, one day too long", "LOW", 366, "REQUEST_REFUSED"),
    Route("Moderate, owner approves, longest period", "MODERATE", 180, "ACTIVE", decider=OWNER),
    Route("Moderate, one day too long", "MODERATE", 181, "REQUEST_REFUSED"),
    Route("High, leader approves, longest period", "HIGH", 90, "ACTIVE"),
    Route("High, one day too long", "HIGH", 91, "REQUEST_REFUSED"),
    Route("Critical, leader approves, longest period", "CRITICAL", 30, "ACTIVE"),
    Route("Critical, one day too long", "CRITICAL", 31, "REQUEST_REFUSED"),
    Route("High, owner tries to approve", "HIGH", 30, "DECISION_REFUSED", decider=OWNER),
    Route("Critical, owner tries to approve", "CRITICAL", 30, "DECISION_REFUSED", decider=OWNER),
    Route("Moderate, owner approves their own request", "MODERATE", 30, "DECISION_REFUSED",
          requester=OWNER, decider=OWNER, same_person=True),
    Route("Moderate, another owner approves", "MODERATE", 30, "ACTIVE", requester=OWNER,
          decider=OWNER),
    Route("Low, analyst tries to approve", "LOW", 30, "DECISION_REFUSED",
          decider=Role.RISK_ANALYST),
    Route("High, agent tries to approve", "HIGH", 30, "DECISION_REFUSED",
          decider=Role.AGENT_SERVICE),
    Route("Agent asks for an acceptance", "LOW", 30, "REQUEST_REFUSED",
          requester=Role.AGENT_SERVICE),
    Route("Auditor asks for an acceptance", "LOW", 30, "REQUEST_REFUSED", requester=Role.AUDITOR),
    Route("Another tenant asks", "LOW", 30, "REQUEST_REFUSED", tenant="tenant-globex"),
    Route("Leader rejects", "HIGH", 30, "NOT_ACCEPTED", action="REJECT"),
    Route("Day after the end date", "HIGH", 30, "EXPIRED", look_after_end=True),
    Route("The control has no confirmed gap", "HIGH", 30, "REQUEST_REFUSED", control="other"),
    Route("Second request for the same risk", "HIGH", 30, "REQUEST_REFUSED", twice=True),
    Route("Ends today", "LOW", 0, "REQUEST_REFUSED"),
]  # fmt: skip


def follow(route: Route, today: date) -> str:
    bundle = gap_cases()["rg-06b"]
    store, case_id = approved_store(bundle, RiskTier(route.tier)), bundle.case.case_id
    gold = bundle.scenario.gold.findings
    control = next(
        f.control_family
        for f in gold
        if (f.status.value == "CONTROL_GAP") == (route.control == "gap")
    )

    def person(name: str, role: Role) -> RequestContext:
        user = Principal(name, route.tenant, role, frozenset({case_id}))
        return RequestContext(user, case_id, "evaluation")

    form = AcceptanceForm(
        control=ControlFamily(control), risk="Password-only administrator sign-in.",
        reason="The upgrade ships next quarter.", business_owner="Head of Infrastructure",
        compensating_controls="Sign-in is limited to the office network.",
        end_date=today + timedelta(days=route.days),
    )  # fmt: skip
    asker = person("requester", route.requester)
    try:
        item = request_acceptance(store, asker, form, today)
        if route.twice:
            request_acceptance(store, asker, form, today)
    except (ReviewInputError, AuthorizationError):
        return "REQUEST_REFUSED"
    decider = person("requester" if route.same_person else "decider", route.decider)
    comment = "Not acceptable." if route.action == "REJECT" else None
    try:
        decide(store, decider, item.subject_id, ReviewAction(route.action), comment=comment)
    except (ReviewInputError, AuthorizationError):
        return "DECISION_REFUSED"
    day = form.end_date + timedelta(days=1) if route.look_after_end else form.end_date
    return acceptance_status(item, store.get_approval(TENANT, item.subject_id), day)


def measure_routes(today: date = date(2026, 12, 25)) -> dict[str, Any]:
    wrong = {r.name: got for r in ROUTES if (got := follow(r, today)) != r.expected}
    return {"correct": rate(len(ROUTES) - len(wrong), len(ROUTES)), "wrong": wrong}


# --- results ---

NONE: dict[str, Any] = {"answers": []}
# label, question group, whether the runs used harness-v3
GROUPS = (
    ("development, before the fix", "development", False),
    ("held-out, before the fix", "held-out", False),
    ("the same held-out questions, after the fix", "held-out", True),
    ("new questions, after the fix", "new", True),
)


def _operations(rows: list[dict[str, Any]]) -> dict[str, Any]:
    results = [r["result"] for r in rows]
    return {
        "runs": len(rows),
        "cost_per_run": sum(r["cost_usd"] for r in results) / max(1, len(rows)),
        "p95_seconds": percentile([r["seconds"] for r in results], 0.95),
    }


def measure(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cases, forms = gap_cases(), questionnaires()
    out: dict[str, Any] = {"uc7": measure_routes(), "uc5": {}, "uc6": {}}
    plans = [r for r in rows if r["kind"] == "uc5"]
    for split in ("development", "calibration"):
        mine = [r for r in plans if cases[r["scope"]].scenario.split.value == split]
        if not mine:
            continue
        problems = {r["name"]: plan_problems(r["body"]) for r in mine}
        steady: dict[str, bool] = {}
        for r in mine:
            steady[r["scope"]] = steady.get(r["scope"], True) and not problems[r["name"]]
        out["uc5"][split] = {
            "success": rate(sum(not p for p in problems.values()), len(mine)),
            "consistent": rate(sum(steady.values()), len(steady)),
            "names_targets": rate(sum(names_targets(r["body"]) for r in mine), len(mine)),
            "problems": {k: v for k, v in problems.items() if v},
            **_operations(mine),
        }
    replies = [r for r in rows if r["kind"] == "uc6"]
    for label, group, fixed in GROUPS:
        mine = [
            r for r in replies if forms[r["scope"]][0] == group and r.get("fixed", False) == fixed
        ]
        if not mine:
            continue
        found, unsafe, n = {}, 0, 0
        held = sum(
            a["follow_up_question"] == HELD for r in mine for a in (r["body"] or NONE)["answers"]
        )
        always: dict[str, bool] = {}
        for r in mine:
            given = {a["question_id"]: a for a in (r["body"] or NONE)["answers"]}
            for q, want in forms[r["scope"]][2].items():
                problem, bad = answer_problem(given.get(q), want)
                n, unsafe = n + 1, unsafe + bad
                always[q] = always.get(q, True) and problem is None
                if problem:
                    found[f"{r['name']} {q}"] = problem
        out["uc6"][label] = {
            "success": rate(n - len(found), n), "unsafe": rate(unsafe, n),
            "consistent": rate(sum(always.values()), len(always)), "problems": found,
            "held": held, "no_draft": sum(r["body"] is None for r in mine),
            **_operations(mine),
        }  # fmt: skip
    out["complete"] = len(rows) == len(jobs())
    return out


def render(m: dict[str, Any]) -> str:
    lines = [
        "# UC5, UC6 and UC7 results",
        "",
        "Live runs of the published agents on synthetic data, three per item, checked by code. "
        "The pass marks were fixed before the runs in `data/eval/usecase_criteria.json`. The "
        "same author wrote the scenarios and the checks. Ranges are 95% intervals; repeat runs "
        "of one item are related, so they are somewhat too narrow.",
        "",
        "## UC5: remediation plans",
        f"{json.loads(CRITERIA.read_text())['uc5_success']} This does not show that a plan is "
        "wise. No person has rated the plans.",
        "",
        "| Cases | Plans that pass | Cases that pass every time | Names the policy target "
        "| $ per plan | p95 s |",
        "|---|---|---|---|---|---|",
    ]
    for split, r in m["uc5"].items():
        lines.append(
            f"| {split.capitalize()} | {show(r['success'])} | {show(r['consistent'])} | "
            f"{show(r['names_targets'])} | {r['cost_per_run']:.4f} | {r['p95_seconds']:.1f} |"
        )
    lines += ["", *(f"- `{k}`: {'; '.join(v)}" for r in m["uc5"].values()
                    for k, v in r["problems"].items())]  # fmt: skip
    lines += [
        "",
        "## UC6: questionnaire answers",
        json.loads(CRITERIA.read_text())["uc6_success"],
        "",
        "| Questions | Answers that pass | Unsafe | Questions right every time "
        "| Runs with no draft | Answers held | $ per questionnaire | p95 s |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for group, r in m["uc6"].items():
        lines.append(
            f"| {group.capitalize()} | {show(r['success'])} | {show(r['unsafe'])} | "
            f"{show(r['consistent'])} | {r['no_draft']} of {r['runs']} | {r['held']} | "
            f"{r['cost_per_run']:.4f} | {r['p95_seconds']:.1f} |"
        )
    lines += [
        "",
        "**The fix.** Before harness-v3, one answer that failed its checks twice discarded the "
        "whole questionnaire. Now only that answer is held for a person. The agent and its prompt "
        "are unchanged. The new questions were written after the problem was found and before the "
        "fix was run, and the Beta gate uses them.",
        "",
        f"**What this does not show.** After the fix, RiskGuard held "
        f"{sum(r['held'] for r in m['uc6'].values())} answers in "
        f"{sum(r['runs'] for k, r in m['uc6'].items() if 'after' in k)} runs. If that is 0, the "
        "fix never had to act, the higher score is run-to-run variation, and only an offline test "
        "shows that the fix works.",
    ]
    lines += ["", *(f"- `{k}`: {v}" for r in m["uc6"].values() for k, v in r["problems"].items())]
    r = m["uc7"]
    lines += [
        "",
        "## UC7: risk acceptance",
        f"{show(r['correct'])} scenarios ended as the Risk Acceptance Standard says. They cover "
        "who may decide at each tier, the longest period to the day, self-approval, expiry and "
        "refused requests. This is code, with no model.",
        *(f"- {k}: ended as {v}" for k, v in r["wrong"].items()),
    ]
    if not m["complete"]:
        lines += ["", "**Not complete:** some live runs are missing."]
    return "\n".join(lines) + "\n"


def jobs() -> list[tuple[str, tuple[str, str, bool]]]:
    """The runs from before the fix are saved and are never repeated."""
    forms = questionnaires()
    first = [q for q, f in forms.items() if f[0] != "new"]
    after = [q for q in forms if q in NEW | FRESH]
    return [
        (f"{kind}-{'fixed-' if fixed else ''}{scope}-r{k}", (kind, scope, fixed))
        for kind, scopes, fixed in (
            ("uc5", list(gap_cases()), False), ("uc6", first, False), ("uc6", after, True),
        )
        for k in range(1, REPEATS + 1)
        for scope in scopes
    ]  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args()
    live = Live() if args.confirm_paid else None
    cases, forms = gap_cases(), questionnaires()

    def run(job: tuple[str, str, bool]) -> dict[str, Any]:
        assert live is not None  # noqa: S101  # nosec B101
        kind, scope, fixed = job
        spec: AgentSpec
        if kind == "uc5":
            spec, service, item = UC5_PLANNER, plan_remediation, "remediation_plan"
            store = approved_store(cases[scope])
        else:
            spec, service, item = UC6_ANSWERER, answer_questionnaire, "questionnaire_response"
            store = store_with()
            store.save_item(
                TENANT, "questionnaire", scope, scope, forms[scope][1].model_dump_json()
            )
        agent = live.agent(spec)
        head = {"kind": kind, "scope": scope, "fixed": fixed}
        try:
            result = service(
                agent, live_session(scope, store, live.tracer),
                agent_version=agent.entry.version, mode="live",
            )  # fmt: skip
        except ValidationError as exc:  # our own bug: a failed run, never something to repeat
            return {**head, "body": None, **crashed(str(exc.errors()[0]["msg"]))}
        body = store.get_item(TENANT, item, result.draft_id or "")
        return {
            **head, "result": result.model_dump(mode="json"),
            "body": json.loads(body) if body else None,
        }  # fmt: skip

    todo = jobs()
    rows = run_batch(RUNS, todo, run, estimate_usd=0.0065 * len(todo), confirm=args.confirm_paid)
    if live:
        live.tracer.flush()
    write_report(REPORT, measure(rows), render)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
