"""Streamlit dashboard. It holds no business logic: everything goes through the API."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from riskguard.app.ui_common import (
    FINDING,
    MODE,
    STATUS,
    TIER_COLOR,
    TIERS,
    call,
    show_flash,
    tier,
    words,
)
from riskguard.app.ui_evaluation import evaluation
from riskguard.app.ui_usecases import (
    agent_governance,
    monitoring,
    questionnaires,
    remediation,
    risk_acceptance,
    show_subject,
    subject_label,
)


def sign_in() -> None:
    personas = call("GET", "/personas")
    with st.sidebar:
        persona = st.selectbox("Signed in as", list(personas), format_func=personas.get)
        st.caption("Demo sign-in with synthetic data. Not production authentication.")
    if st.session_state.get("persona") != persona or "token" not in st.session_state:
        session = call("POST", "/session", {"persona": persona})
        st.session_state.update(persona=persona, token=session["token"], role=session["role"])


def overview() -> None:
    st.title("Vendor risk overview")
    data = call("GET", "/overview")
    columns = st.columns(4)
    columns[0].metric("Waiting for review", data["pending"])
    columns[1].metric("Open control gaps", data["open_gaps"])
    columns[2].metric("Controls lacking evidence", data["unresolved"])
    if data["spend"]:
        spent = data["spend"]
        columns[3].metric("Model spend", f"${spent['used']:.2f}", f"cap ${spent['cap']:.0f}",
                          delta_color="off", delta_arrow="off")  # fmt: skip
    else:
        columns[3].metric("Vendors", data["vendors"])

    counts = [data["by_tier"][t] for t in TIERS]
    st.subheader("Cases by risk tier")
    figure = go.Figure(
        go.Bar(
            x=counts, y=[tier(t) for t in TIERS], orientation="h", text=counts,
            textposition="outside", cliponaxis=False, width=0.5,
            marker={"color": [TIER_COLOR[t] for t in TIERS], "cornerradius": 4},
            hovertemplate="%{y}: %{x} cases<extra></extra>",
        )
    )  # fmt: skip
    figure.update_layout(
        height=230, margin={"l": 0, "r": 30, "t": 5, "b": 5}, showlegend=False,
        yaxis={"autorange": "reversed", "title": None}, xaxis={"visible": False},
    )  # fmt: skip
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": False})
    st.caption(
        "Final tier where a person has decided, otherwise the proposed tier. All data is synthetic."
    )

    rows = call("GET", "/cases")
    where_risk_sits(rows)
    st.subheader("Cases")
    left, right = st.columns(2)
    tiers = left.multiselect("Tier", TIERS, format_func=str.capitalize, placeholder="All tiers")
    states = right.multiselect(
        "Status", sorted({r["status"] for r in rows}), format_func=STATUS.get,
        placeholder="All statuses",
    )  # fmt: skip
    shown = [
        r for r in rows
        if (not tiers or r["tier"] in tiers) and (not states or r["status"] in states)
    ]  # fmt: skip
    shown.sort(key=lambda r: (-TIERS.index(r["tier"]), -r["score"]))
    st.dataframe(
        pd.DataFrame(
            {
                "Case": [r["case_id"] for r in shown],
                "Vendor": [r["vendor"] for r in shown],
                "Tier": [tier(r["tier"]) for r in shown],
                "Policy score": [r["score"] for r in shown],
                "Gaps": [r["open_gaps"] for r in shown],
                "Lacking evidence": [r["unresolved"] for r in shown],
                "Status": [STATUS[r["status"]] for r in shown],
            }
        ),
        hide_index=True, width="stretch",
    )  # fmt: skip


def where_risk_sits(rows: list[dict[str, Any]]) -> None:
    """High and Critical cases by data sensitivity and business criticality."""
    data = ("public", "internal", "confidential", "restricted")
    critical = ("low", "moderate", "high", "mission_critical")
    high = [r for r in rows if r["tier"] in ("HIGH", "CRITICAL")]
    counts = [
        [sum(r["criticality"] == c and r["data_sensitivity"] == d for r in high) for d in data]
        for c in critical
    ]
    st.subheader("Where High and Critical cases sit")
    figure = go.Figure(
        go.Heatmap(
            z=counts, x=[words(d) for d in data], y=[words(c) for c in critical],
            text=counts, texttemplate="%{text}", xgap=2, ygap=2, showscale=False,
            colorscale=[[0, "#eef4fc"], [1, "#1f5fbf"]],
            hovertemplate="%{y} criticality, %{x} data: %{z} cases<extra></extra>",
        )
    )  # fmt: skip
    figure.update_layout(
        height=260, margin={"l": 0, "r": 0, "t": 5, "b": 5},
        xaxis={"title": "Data sensitivity"}, yaxis={"title": "Business criticality"},
    )  # fmt: skip
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": False})


def show_findings(result: dict[str, Any]) -> None:
    for f in result["findings"]:
        by = "policy rules" if f["decision_path"] == ["rules"] else "AI agent, checked in code"
        title = f"{FINDING[f['status']]}  ·  {words(f['control_family'])}"
        with st.expander(title, expanded=f["status"] != "CONTROL_EFFECTIVE"):
            st.write(f["rationale"])
            for c in f["citations"]:
                st.markdown("> " + c["quote"].replace("\n", " "))
                st.caption(f"{words(c['kind'])} {c['source_id']}")
            action = "" if f["next_action"] == "NONE" else f"  ·  Next: {words(f['next_action'])}"
            st.caption(f"Decided by {by}  ·  Uncertainty {f['uncertainty'].lower()}{action}")


def show_run(result: dict[str, Any]) -> None:
    st.caption(
        f"{MODE[result['mode']]}  ·  {result['agent_name']} v{result['agent_version']}  ·  "
        f"{result['model']}"
    )
    if result["draft_id"] is None:
        reason = words(result["stop_reason"])
        st.warning(f"The agent did not produce a draft ({reason}). A person needs to assess this.")
        for problem in result["problems"]:
            st.write("- " + problem)
    if result["summary"]:
        st.info(result["summary"])
    a, b = st.columns(2)
    a.metric("Policy tier (minimum)", tier(result["policy_tier"]))
    b.metric("Proposed tier", tier(result["proposed_tier"]))
    show_findings(result)
    if result["unresolved_questions"]:
        st.markdown("**Open questions**")
        for question in result["unresolved_questions"]:
            st.write("- " + question)


def assessment() -> None:
    st.title("Vendor assessment")
    show_flash()
    rows = {r["case_id"]: r for r in call("GET", "/cases")}
    if st.session_state["role"] == "risk_analyst":
        new_case(rows)
    # Cases with a recorded run come first, so the free demo works straight away.
    order = sorted(rows, key=lambda c: (not rows[c]["recorded"], c))
    wanted = st.session_state.pop("open_case", None)
    case_id = st.selectbox(
        "Case", order, index=order.index(wanted) if wanted in order else 0,
        format_func=lambda c: f"{c}  ·  {rows[c]['vendor']}  ·  {STATUS[rows[c]['status']]}",
    )  # fmt: skip
    data = call("GET", f"/cases/{case_id}")
    vendor, info = data["file"]["vendor"], data["summary"]
    st.markdown(
        f"**{vendor['name']}**: {words(vendor['category'])}, {vendor['data_sensitivity']} data, "
        f"{vendor['access_level']} access, {words(vendor['criticality']).lower()} criticality"
    )

    settings = call("GET", "/overview")
    waiting = info["status"] == "PENDING_REVIEW"
    no_live = waiting or not settings["live_enabled"]
    if settings["can_run_agent"]:
        left, right = st.columns(2)
        if left.button("Replay recorded run (free)", disabled=not info["recorded"] or waiting,
                       type="primary", width="stretch"):  # fmt: skip
            with st.spinner("Replaying the model, running the real tools and checks"):
                call("POST", f"/cases/{case_id}/assess", {"mode": "replay"})
            st.session_state.update(flash="Replay finished.", open_case=case_id)
            st.rerun()
        with right.popover("Run live agent (paid)", disabled=no_live,
                           width="stretch"):  # fmt: skip
            st.write("Calls the Foundry agent. A run costs about $0.01 and takes about 10 seconds.")
            if st.button("Confirm and run"):
                with st.spinner("The agent is investigating"):
                    call("POST", f"/cases/{case_id}/assess", {"mode": "live", "confirm_paid": True})
                st.session_state.update(flash="Live run finished.", open_case=case_id)
                st.rerun()
    else:
        st.caption("Only a risk analyst can start an assessment.")

    result, evidence, score = st.tabs(["Assessment", "Evidence", "Scoring"])
    with result:
        if data["runs"]:
            show_run(data["runs"][0])
        else:
            st.write("This case has not been assessed yet.")
    with evidence:
        for e in data["file"]["evidence"]:
            expired = "  ·  ⚠️ expired" if e["evidence_id"] in data["stale_evidence"] else ""
            with st.expander(f"{words(e['evidence_type'])}  ·  {e['evidence_id']}{expired}"):
                st.text(e["content"])  # untrusted text: never rendered as markdown
                st.caption(f"Observed {e['observed_at'][:10]}, version {e['source_version']}")
    with score:
        s = data["scoring"]
        a, b, c = st.columns(3)
        a.metric("Policy score (0–100)", f"{s['heuristic']['residual']:.0f}")
        b.metric("Policy tier", tier(s["heuristic"]["tier"]))
        c.metric("ML tier (advisory)", tier(s["ml_tier"]))
        for reason in s["escalation_reasons"]:
            st.write("- " + reason)
        for r in s["remediation"]:
            st.write(
                f"- {words(r['control_family'])}: about {r['days']} days to fix, give or take "
                f"{r['typical_error_days']:.0f} (estimate from synthetic history)"
            )


def new_case(rows: dict[str, dict[str, Any]]) -> None:
    vendors = {r["vendor_id"]: r["vendor"] for r in rows.values()}
    families = ["access_control", "encryption", "incident_response", "business_continuity",
                "subprocessor_management"]  # fmt: skip
    with st.expander("New case"), st.form("new_case", border=False):
        title = st.text_input("Title", max_chars=200)
        vendor = st.selectbox("Vendor", list(vendors), format_func=vendors.get)
        scope = st.multiselect("Controls to assess", families, format_func=words)
        if st.form_submit_button("Create case"):
            body = {"title": title, "scope": {"vendor_id": vendor, "control_families": scope}}
            created = call("POST", "/cases", body)
            st.session_state.update(flash="Case created.", open_case=created["case_id"])
            st.rerun()


def review() -> None:
    st.title("Review queue")
    show_flash()
    records = call("GET", "/approvals")
    pending = [r for r in records if r["state"] == "PENDING_REVIEW"]
    if not pending:
        st.write("Nothing is waiting for review.")
    else:
        choice = st.selectbox(
            f"{len(pending)} waiting", pending,
            format_func=subject_label,
        )  # fmt: skip
        if choice["subject_type"] == "risk_assessment":
            data = call("GET", f"/cases/{choice['case_id']}")
            run = next((r for r in data["runs"] if r["draft_id"] == choice["subject_id"]), None)
            st.markdown(f"**{data['file']['vendor']['name']}**")
            if run:
                show_run(run)
        else:
            show_subject(choice)
        st.divider()
        decide(choice)

    done = [r for r in records if r["state"] not in ("PENDING_REVIEW", "DRAFT")]
    if done:
        st.subheader("Decided")
        st.dataframe(
            pd.DataFrame(
                {
                    "Item": [r["case_id"] for r in done],
                    "Type": [words(r["subject_type"]) for r in done],
                    "Decision": [STATUS[r["state"]] for r in done],
                    "Proposed": [outcome(r["proposed_outcome"]) for r in done],
                    "Final": [outcome(r["final_outcome"]) for r in done],
                    "By": [r["history"][-1]["actor_id"] for r in done],
                    "Reason": [r["history"][-1]["comment"] or "" for r in done],
                }
            ),
            hide_index=True, width="stretch",
        )  # fmt: skip


def outcome(value: str | None) -> str:
    return "None" if value is None else tier(value) if value in TIERS else words(value.lower())


def decide(record: dict[str, Any]) -> None:
    role = st.session_state["role"]
    if role not in ("risk_owner", "grc_leader"):
        st.info(f"This decision belongs to the {words(record['decided_by']).lower()}.")
        return
    if role == "risk_owner" and record["decided_by"] == "grc_leader":
        st.info("High and Critical risks are decided by the GRC leader.")
        return
    tiered = record["proposed_outcome"] in TIERS
    labels = {
        "APPROVE": f"Approve as {record['proposed_outcome'].capitalize()}" if tiered else "Approve",
        "OVERRIDE": "Change the tier",
        "REJECT": "Reject",
        "RETURN_FOR_REWORK": "Send back for rework",
    }
    if not tiered:
        labels.pop("OVERRIDE")
    action = st.radio("Your decision", list(labels), format_func=labels.get, horizontal=True)
    new_tier = None
    if action == "OVERRIDE":
        others = [t for t in TIERS if t != record["proposed_outcome"]]
        new_tier = st.selectbox("New tier", others, format_func=tier)
    needed = action in ("OVERRIDE", "REJECT")
    comment = st.text_area("Reason" + (" (required)" if needed else " (optional)"), max_chars=2000)
    if st.button("Record decision", type="primary"):
        if needed and not comment.strip():
            st.error("Please give a reason.")
            return
        body = {"action": action, "comment": comment or None, "override_outcome": new_tier}
        call("POST", f"/approvals/{record['subject_id']}/decision", body)
        st.session_state["flash"] = f"Decision recorded for {record['case_id']}."
        st.rerun()


def agent_runs() -> None:
    st.title("Agent runs")
    runs = call("GET", "/runs")
    if not runs:
        st.write("No runs yet.")
        return
    st.dataframe(
        pd.DataFrame(
            {
                "Case": [r["case_id"] for r in runs],
                "Type": [MODE[r["mode"]] for r in runs],
                "Result": [words(r["stop_reason"]) for r in runs],
                "Agent": [f"{r['agent_name']} v{r['agent_version']}" for r in runs],
                "Tool calls": [r["tool_calls"] for r in runs],
                "Tokens": [r["tokens"] for r in runs],
                "Cost (USD)": [r["cost_usd"] for r in runs],
                "Seconds": [round(r["seconds"], 1) for r in runs],
                "Langfuse trace": [r["trace_id"] or "" for r in runs],
            }
        ),
        hide_index=True, width="stretch",
        column_config={"Cost (USD)": st.column_config.NumberColumn(format="%.4f")},
    )  # fmt: skip
    st.caption("Costs are estimates. Replays cost nothing and are not sent to Langfuse.")


def audit() -> None:
    st.title("Audit trail")
    data = call("GET", "/audit")
    if data["chain_intact"]:
        st.success("The audit chain is intact: no recorded event was changed.")
    else:
        st.error("The audit chain is broken: an event was changed or removed.")
    events = data["events"]
    st.dataframe(
        pd.DataFrame(
            {
                "Time": [e["timestamp"][:19].replace("T", " ") for e in events],
                "Who": [e["actor_id"] for e in events],
                "Action": [e["action"] for e in events],
                "Result": [words(e["outcome"]) for e in events],
                "Case": [e["case_id"] or "" for e in events],
                "Details": [str({k: v for k, v in e["details"].items() if v}) for e in events],
            }
        ),
        hide_index=True, width="stretch",
    )  # fmt: skip


st.set_page_config(page_title="RiskGuard AI", page_icon="🛡️", layout="wide")
sign_in()
pages = [
    st.Page(overview, title="Overview", icon="📊", default=True),
    st.Page(assessment, title="Assessment", icon="🔎"),
    st.Page(monitoring, title="Monitoring", icon="📡"),
    st.Page(agent_governance, title="AI agents", icon="🧭"),
    st.Page(remediation, title="Remediation", icon="🛠️"),
    st.Page(questionnaires, title="Questionnaires", icon="📝"),
    st.Page(risk_acceptance, title="Risk acceptance", icon="⏳"),
    st.Page(review, title="Review queue", icon="✅"),
    st.Page(agent_runs, title="Agent runs", icon="🤖"),
    st.Page(evaluation, title="Evaluation", icon="📏"),
]
if st.session_state["role"] in ("grc_leader", "auditor"):
    pages.append(st.Page(audit, title="Audit trail", icon="📜"))
st.navigation(pages).run()
