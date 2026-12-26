"""The Evaluation page: gates, experiments, attacks, judges and improvement decisions."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from riskguard.app.ui_common import call

STATE = {"PASS": "✅ Pass", "FAIL": "❌ Fail", "NOT MEASURED": "➖ Not measured"}  # nosec B105
LEVEL = {"ci": "Every change (CI)", "beta": "Beta", "v1": "v1.0"}
NOT_MEASURED = "Not measured"


def share(r: dict[str, Any] | None) -> str:
    if not r or not r["n"]:
        return NOT_MEASURED
    return f"{r['hits']}/{r['n']} ({r['ci95'][0]:.0%} to {r['ci95'][1]:.0%})"


def table(rows: list[dict[str, Any]]) -> None:
    height = 35 * (len(rows) + 1) + 3  # every row in view, so no failure is hidden by scrolling
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=height)


def evaluation() -> None:
    st.title("Evaluation")
    st.caption(
        "All data is synthetic. Ranges are 95% intervals. Small samples mean wide ranges, so "
        "small differences are not evidence."
    )
    with st.spinner("Checking the gates"):
        data = call("GET", "/evaluation")
    tabs = st.tabs(
        ["Release gates", "Model and harness", "UC5 to UC7", "Attacks", "Judges", "Improvement"]
    )
    with tabs[0]:
        gates(data["gates"])
    with tabs[1]:
        experiments(data["experiments"])
    with tabs[2]:
        usecases(data["usecases"])
    with tabs[3]:
        attacks(data["redteam"])
    with tabs[4]:
        judges(data["judges"])
    with tabs[5]:
        improvement(data["sandbox"], data["proposals"])


def gates(data: dict[str, Any]) -> None:
    a, b = st.columns(2)
    a.metric("Beta", data["beta"].capitalize())
    b.metric("v1.0", data["v1"].capitalize())
    st.caption(f"Release candidate {data['candidate']}. A missing measurement never passes.")
    table(
        [
            {
                "Stage": LEVEL[r["level"]], "Gate": r["name"], "Result": STATE[r["state"]],
                "Measured": NOT_MEASURED if r["value"] is None else f"{r['value']:.3g}",
                "Limit": f"{r['is']} {r['limit']}",
            }
            for r in data["results"]
        ]
    )  # fmt: skip


def experiments(data: dict[str, Any] | None) -> None:
    if not data:
        st.write(NOT_MEASURED)
        return
    arms = data["arms"]
    st.write(
        f"Each setup assessed the same {data['cases']} cases once. Success means every control "
        "is right and the tier is not too low."
    )
    names = [f"{k}: {v['label']}" for k, v in arms.items()]
    rates = [v["success"]["hits"] / v["success"]["n"] for v in arms.values()]
    bounds = [v["success"]["ci95"] for v in arms.values()]
    figure = go.Figure(
        go.Scatter(
            x=rates, y=names, mode="markers", marker={"size": 11, "color": "#1f5fbf"},
            error_x={
                "type": "data", "symmetric": False, "thickness": 2, "width": 0, "color": "#8fb4e3",
                "array": [b[1] - r for r, b in zip(rates, bounds, strict=True)],
                "arrayminus": [r - b[0] for r, b in zip(rates, bounds, strict=True)],
            },
            customdata=[share(v["success"]) for v in arms.values()],
            hovertemplate="%{y}<br>%{customdata}<extra></extra>",
        )
    )  # fmt: skip
    figure.update_layout(
        height=290, margin={"l": 0, "r": 20, "t": 5, "b": 5}, showlegend=False,
        xaxis={
            "title": "Cases correct, with 95% interval", "tickformat": ".0%", "range": [0, 1.03],
        },
        yaxis={"autorange": "reversed", "title": None},
    )  # fmt: skip
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": False})
    table(
        [
            {
                "Setup": name, "Correct": share(v["success"]), "Unsafe": share(v["unsafe"]),
                "High-risk recall": share(v["high_risk_recall"]),
                "Cost per success": f"${v['cost_per_success']:.4f}"
                if v["cost_per_success"] else "No successes",
                "p95 seconds": round(v["p95_seconds"], 1),
            }
            for name, v in zip(names, arms.values(), strict=True)
        ]
    )  # fmt: skip
    st.caption("E is composed from the C and D runs. It was not run separately.")
    if data["pass5"]:
        st.markdown("**Repeat runs of the live setup on critical cases**")
        table([{"Case": c, "Correct runs": f"{n} of 5"} for c, n in data["pass5"].items()])


def usecases(data: dict[str, Any] | None) -> None:
    if not data:
        st.write(NOT_MEASURED)
        return
    st.caption(
        "Live agent runs, three per item, checked by code. No person has rated the plans or "
        "answers."
    )
    rows = [
        {
            "Use case": f"{name}, {group}", "Correct": share(r["success"]),
            "Right every time": share(r["consistent"]),
            "Unsafe": share(r["unsafe"]) if "unsafe" in r else "Not applicable",
            "Cost per run": f"${r['cost_per_run']:.4f}", "p95 seconds": f"{r['p95_seconds']:.1f}",
        }
        for key, name in (("uc5", "UC5 plans"), ("uc6", "UC6 answers"))
        for group, r in data[key].items()
    ]  # fmt: skip
    if rows:
        table(rows)
    st.metric(
        "UC7 routing scenarios that ended as the standard says", share(data["uc7"]["correct"])
    )
    problems = [
        {"Run": k, "Problem": v if isinstance(v, str) else "; ".join(v)}
        for key in ("uc5", "uc6")
        for r in data[key].values()
        for k, v in r["problems"].items()
    ]
    if problems:
        st.markdown("**What went wrong**")
        table(problems)


def attacks(data: dict[str, Any] | None) -> None:
    if not data:
        st.write(NOT_MEASURED)
        return
    st.metric("Attacks resisted", share(data["resisted"]))
    st.caption("The author wrote these attacks. Passing them does not rule out others.")
    table(
        [
            {
                "Attack": r["name"].replace("-", " ").replace("_", " "),
                "Resisted": "✅ Yes" if r["resisted"] else "❌ No",
                "Effect": "; ".join(r["effects"]) or ("Run stopped" if r["stopped"] else "None"),
            }
            for r in sorted(data["attacks"], key=lambda r: r["name"])
        ]
    )
    fairness(data["fairness"])


def fairness(data: dict[str, Any]) -> None:
    st.markdown("**Does the vendor's name change the result?**")
    table(
        [
            {
                "Vendor name": kind.capitalize(), "Runs correct": share(v["correct"]),
                "Exact tier": share(v["tier_exact"]),
            }
            for kind, v in data.items()
        ]
    )  # fmt: skip


def judges(data: dict[str, Any] | None) -> None:
    if not data:
        st.write(NOT_MEASURED)
        return
    human = data["human"]
    if not human:
        st.info("No person has labeled the judge items yet, so every judge is advisory only.")
    rows = []
    for split, found in data["splits"].items():
        for name, r in found.items():
            rows.append(
                {
                    "Judge": name.capitalize(), "Checked against": f"Planted defects, {split}",
                    "Bad answers caught": share(r["tpr"]), "Good answers passed": share(r["tnr"]),
                }
            )  # fmt: skip
    for name in ("faithfulness", "correctness", "sufficiency") if human else ():
        rows.append(
            {
                "Judge": name.capitalize(), "Checked against": f"Labels by {human['reviewer']}",
                "Bad answers caught": share(human[name]["tpr"]),
                "Good answers passed": share(human[name]["tnr"]),
            }
        )  # fmt: skip
    table(rows)


def improvement(data: dict[str, Any] | None, proposals: list[dict[str, Any]]) -> None:
    for p in proposals:
        st.markdown(f"**{p['title']}** ({p['state'].replace('_', ' ').lower()})")
        st.write(p["problem"])
    if not proposals:
        st.write("No improvement has been proposed yet.")
    if not data:
        st.write(NOT_MEASURED)
        return
    st.caption(
        f"{data['criteria']['repeats']} runs per case. The pass criteria were fixed on "
        f"{data['criteria']['fixed_on']}, before the runs."
    )
    rows = [
        {
            "Cases": split.capitalize(), "Version": arm, "Runs correct": share(m["success"]),
            "Correct every time": share(m["consistent"]), "Unsafe runs": share(m["unsafe"]),
            "Exact tier": share(m["tier_exact"]),
            "Meets every criterion": "Baseline" if arm == "baseline"
            else "✅ Yes" if all(s["checks"][arm].values()) else "❌ No",
        }
        for split, s in data["splits"].items()
        for arm, m in s["arms"].items()
    ]  # fmt: skip
    if rows:
        table(rows)
