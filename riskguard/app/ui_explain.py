"""The How it works page: the problem, the solution and the build of each use case.

The text is in `explain.py`. Every result is read from the evaluation reports, so a number here
cannot drift from what was measured, and a missing report shows as not measured.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import streamlit as st

from riskguard.app.explain import AGENT, CODE, DATA, ENGINE, ML, PERSON, RULES, USE_CASES, UseCase
from riskguard.app.ui_common import call
from riskguard.app.ui_evaluation import NOT_MEASURED, share
from riskguard.app.ui_usecases import table

# Fill and border for each kind of step. The kind is also written on the step itself.
STEP_COLOR = {
    DATA: ("#f1f0ee", "#8a8883"), RULES: ("#e3edfb", "#2a6fdb"), ML: ("#e0f3ec", "#1b8a63"),
    AGENT: ("#efe6fb", "#7a4bc4"), CODE: ("#fdf0d9", "#b87a0b"), PERSON: ("#fbe4e4", "#c43c3d"),
}  # fmt: skip
OVERVIEW = "Overview"
LAYERS = (RULES, ML, AGENT, "RAG", PERSON)
Row = tuple[str, str]


def diagram(steps: Iterable[tuple[str, str]]) -> str:
    """A left-to-right flow in Graphviz text. The browser draws it."""
    nodes = []
    for n, (kind, text) in enumerate(steps):
        fill, line = STEP_COLOR[kind]
        end = '<br align="left"/>'  # browsers and Graphviz measure text differently
        body = "".join(line + end for line in text.split("\n"))
        nodes.append(
            f'n{n} [label=<<b>{kind}</b>{end}{body}>, fillcolor="{fill}", color="{line}"];'
        )
    links = " -> ".join(f"n{n}" for n in range(len(nodes)))
    return (
        'digraph { rankdir=LR; bgcolor="transparent"; nodesep=0.2; ranksep=0.3; '
        'node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=12, '
        'fontcolor="#1f1f1f", margin="0.15,0.1", height=0.85]; '
        f'edge [color="#8a8883", arrowsize=0.7]; {" ".join(nodes)} {links}; }}'
    )


# --- measured results, one function per use case ---


def _uc1(d: dict[str, Any]) -> list[Row]:
    live, runs = d["experiments"]["arms"]["C"], d["experiments"]["pass5"]
    return [
        ("Test cases fully correct", share(live["success"])),
        ("Unsafe results", share(live["unsafe"])),
        ("Attacks resisted", share(d["redteam"]["resisted"])),
        ("Critical cases right 5 times out of 5",
         f"{sum(v == 5 for v in runs.values())}/{len(runs)}"),
        ("Cost per correct case", f"${live['cost_per_success']:.3f}"),
        ("95% of runs finish within", f"{live['p95_seconds']:.1f} seconds"),
    ]  # fmt: skip


def _uc2(d: dict[str, Any]) -> list[Row]:
    tier, days, rules = (d["scoring"][k] for k in ("tier", "regression", "rules"))
    model = next(v for k, v in tier["arms"].items() if k.startswith("ml"))
    policy, n, high = tier["arms"]["heuristic"], tier["n_eval"], tier["n_high_risk"]
    return [
        ("Controls the rules decided alone",
         f"{rules['correct']}/{rules['n_controls']}, {rules['wrong']} wrong"),
        ("Tier correct, rules", f"{policy['accuracy']:.0%} of {n}"),
        ("Tier correct, ML", f"{model['accuracy']:.0%} of {n}"),
        ("High-risk vendors caught, rules", f"{policy['high_risk_caught']}/{high}"),
        ("High-risk vendors caught, ML", f"{model['high_risk_caught']}/{high}"),
        ("Average error in days to fix",
         f"{days['arms']['linear']['mae']:.1f} days, against "
         f"{days['arms']['median']['mae']:.1f} when always guessing the median"),
    ]  # fmt: skip


def _uc3(d: dict[str, Any]) -> list[Row]:
    merged, odd = d["baselines"]["duplicates"], d["baselines"]["anomalies"]["calibration"]
    forest, fixed = odd["isolation forest"], odd["fixed threshold"]
    return [
        ("Reports merged into events", f"{merged['reports']} into {merged['found_events']}, "
         f"{merged['expected_events']} expected"),
        ("Unusual weeks caught, ML", f"{forest['true_alerts']}/{forest['k']}"),
        ("False alerts, ML", f"{forest['false_alerts']} in {forest['weeks']} weeks"),
        ("Unusual weeks caught, simple threshold", f"{fixed['true_alerts']}/{fixed['k']}"),
        ("False alerts, simple threshold", f"{fixed['false_alerts']} in {fixed['weeks']} weeks"),
    ]  # fmt: skip


def _uc4(d: dict[str, Any]) -> list[Row]:
    found = d["baselines"]["agent_scenarios"]
    return [("Test agents judged correctly", f"{found['correct']}/{found['n']}")]


def _uc5(d: dict[str, Any]) -> list[Row]:
    held = d["usecases"]["uc5"]["calibration"]
    return [
        ("Plans that pass every check", share(held["success"])),
        ("Cases that pass every time", share(held["consistent"])),
        ("Plans that name the policy target", share(held["names_targets"])),
        ("Cost per plan", f"${held['cost_per_run']:.3f}"),
    ]


def _uc6(d: dict[str, Any]) -> list[Row]:
    new = d["usecases"]["uc6"]["new questions, after the fix"]
    return [
        ("Answers that pass, new questions", share(new["success"])),
        ("Unsafe answers", share(new["unsafe"])),
        ("Questions right every time", share(new["consistent"])),
        ("Cost per questionnaire", f"${new['cost_per_run']:.3f}"),
    ]


def _uc7(d: dict[str, Any]) -> list[Row]:
    return [("Scenarios with the right outcome", share(d["usecases"]["uc7"]["correct"]))]


RESULTS: dict[str, tuple[Callable[[dict[str, Any]], list[Row]], str]] = {
    "UC1": (_uc1, "Live runs on held-out synthetic cases."),
    "UC2": (_uc2, "Held-out synthetic data. The rules row uses development cases."),
    "UC3": (_uc3, "Held-out synthetic activity. The merging row uses all synthetic reports."),
    "UC4": (_uc4, "Synthetic scenarios checked by code. No model takes part."),
    "UC5": (_uc5, "Live runs on held-out synthetic cases, three per case."),
    "UC6": (_uc6, "Live runs on new synthetic questions, three per questionnaire."),
    "UC7": (_uc7, "Synthetic scenarios checked by code. No model takes part."),
}


def results(code: str, data: dict[str, Any]) -> list[Row]:
    try:
        return RESULTS[code][0](data)
    except (KeyError, TypeError, StopIteration):  # a report is missing or has changed shape
        return [("Results", NOT_MEASURED)]


# --- the page ---


def how_it_works() -> None:
    st.title("How it works")
    st.write("The problem behind each use case, and how RiskGuard solves it.")
    names = {OVERVIEW: OVERVIEW} | {u.code: f"{u.code} {u.title}" for u in USE_CASES}
    choice = st.radio(
        "Choose a use case", list(names), format_func=names.get, horizontal=True, key="explain"
    )
    if choice == OVERVIEW:
        overview()
    else:
        one(next(u for u in USE_CASES if u.code == choice))


def run_link() -> None:
    if page := st.session_state.get("run_page"):  # set in ui.py
        st.page_link(page, label="Try it on the Run use cases page", icon="▶️")


def overview() -> None:
    a, b, c = st.columns(3)
    a.metric("Use cases", len(USE_CASES))
    b.metric("With an AI agent", sum(AGENT in u.made_with for u in USE_CASES))
    c.metric("Where AI makes the final decision", 0)

    st.subheader("The seven problems")
    table(
        {
            "Use case": [f"{u.code} {u.title}" for u in USE_CASES],
            "Problem": [u.short_problem for u in USE_CASES],
            "Main user": [u.user for u in USE_CASES],
        }
    )
    st.subheader("One engine, used seven times")
    st.write(
        "The controls were built first, so each use case only adds its own rules, data and checks. "
        "Use cases without an agent skip that step, and scoring and monitoring need no approval."
    )
    st.graphviz_chart(diagram(ENGINE), width="stretch")
    table(
        {
            "Part": ["Access", "Rules", "Agent run", "Limits", "Checks", "Decision", "Records"],
            "How it was built": [
                "FastAPI checks the role and the case on every request.",
                "Python rules read a versioned policy file and decide the clear facts.",
                "Agents are defined in code and published to Microsoft Foundry with a version.",
                "12 tool calls, 8 steps, 90 seconds and 24,000 tokens a run. $10 for the project.",
                "Code verifies the answer, allows one repair, then stops safely.",
                "The right role approves or rejects. Nobody approves their own request.",
                "A tamper-evident audit log, and a Langfuse trace for every live agent run.",
            ],
        }
    )
    st.subheader("What each use case is made of")
    table(
        {"Use case": [f"{u.code} {u.title}" for u in USE_CASES]}
        | {k: ["✅" if k in u.made_with else "" for u in USE_CASES] for k in LAYERS}
    )
    st.caption(
        "RAG means the agent looks up approved text before it answers. An agent is used only where "
        "the work means reading and writing language."
    )
    run_link()


def one(u: UseCase) -> None:
    st.header(f"{u.code}. {u.title}")
    left, right = st.columns(2)
    with left.container(border=True, height="stretch"):
        st.markdown("**The problem**")
        st.write(u.problem)
        st.markdown(f"**Who has it:** {u.user}")
        st.markdown(f"**Why it matters:** {u.impact}")
    with right.container(border=True, height="stretch"):
        st.markdown("**The solution**")
        st.write(u.solution)
        st.markdown(f"**Example:** {u.example}")

    st.subheader("The flow")
    st.graphviz_chart(diagram(u.flow), width="stretch")

    st.subheader("How it was built")
    for n, (name, detail) in enumerate(u.steps, 1):
        st.markdown(f"{n}. **{name}.** {detail}")

    st.subheader("Why an agent, or why not")
    st.write(u.choice)

    st.subheader("What could go wrong")
    table({"Risk": [r for r, _ in u.controls], "What stops it": [c for _, c in u.controls]})

    st.subheader("Measured results")
    found = results(u.code, call("GET", "/evaluation"))
    table({"Measure": [m for m, _ in found], "Result": [v for _, v in found]})
    st.caption(RESULTS[u.code][1] + " Ranges are 95% intervals.")
    st.markdown(f"**Known limits:** {u.limits}")
    with st.expander("Where the code is"):
        for path in u.files:
            st.markdown(f"- `{path}`")
    run_link()
