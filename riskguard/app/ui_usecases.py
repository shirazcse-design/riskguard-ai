"""Dashboard pages for UC3 to UC7."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from riskguard.app.ui_common import (
    STATUS,
    call,
    finished,
    run_buttons,
    show_flash,
    show_stop,
    tier,
    words,
)

CHECK = {"PASS": "✅ Pass", "GAP": "❌ Gap", "MISSING_EVIDENCE": "❔ Missing evidence"}  # nosec B105
ACCEPTANCE = {
    "WAITING": "Waiting for review",
    "ACTIVE": "Active",
    "EXPIRED": "Expired, risk is open again",
    "NOT_ACCEPTED": "Not accepted",
}
CLOSURE = {
    "CLOSED": "✅ Closed",
    "REOPENED": "❌ Stays open",
    "NEEDS_REVIEW": "❔ Needs a person",
}
LINE, MARK = "#2a6fdb", "#dc3c3d"


def table(rows: dict[str, list[Any]]) -> None:
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def quotes(citations: list[dict[str, str]]) -> None:
    for c in citations:
        st.markdown("> " + c["quote"].replace("\n", " "))
        st.caption(c["source_id"])


# --- shared by the use-case pages and the review queue ---


def show_plan(plan: dict[str, Any]) -> None:
    st.info(plan["summary"])
    late = " The deadline has already passed." if plan["overdue"] else ""
    st.caption(
        f"{tier(plan['tier'])}, assessment approved {plan['approved_on']}. Policy deadline "
        f"{plan['deadline']}.{late}"
    )
    for item in plan["items"]:
        with st.container(border=True):
            st.markdown(f"**{words(item['control'])}**: {words(item['treatment'].lower())}")
            st.write(item["action"])
            st.caption(
                f"Owner: {item['owner_title']}. Estimated work: about {item['estimated_days']} "
                "days (from synthetic history)."
            )
            table(
                {
                    "Due": [m["due"] for m in item["milestones"]],
                    "Milestone": [m["title"] for m in item["milestones"]],
                    "Type": [words(m["kind"]) for m in item["milestones"]],
                }
            )
            if item["interim_control"]:
                st.write("Until then: " + item["interim_control"])
            st.write("Evidence needed to close: " + item["closure_evidence"])
            with st.expander("Sources"):
                quotes(item["citations"])
    if plan["evidence_requests"]:
        names = ", ".join(words(c).lower() for c in plan["evidence_requests"])
        st.write(f"Still lacking evidence, so not planned as gaps: {names}.")
    for question in plan["unresolved_questions"]:
        st.write("- " + question)


def show_answers(response: dict[str, Any]) -> None:
    text = {q["question_id"]: q["text"] for q in response["questionnaire"]["questions"]}
    for a in response["answers"]:
        with st.container(border=True):
            st.text(text[a["question_id"]])  # customer text: never rendered as markdown
            if a["status"] == "ANSWERED":
                st.markdown("✅ **Draft answer**")
                st.write(a["answer"])
                quotes(a["citations"])
            else:
                st.markdown("❔ **No approved source. Ask internally:**")
                st.write(a["follow_up_question"])


def show_agent(assessment: dict[str, Any]) -> None:
    a, b = st.columns(2)
    a.metric("Proposed risk tier", tier(assessment["tier"]))
    b.metric("Meets the standard", "Yes" if assessment["release_ready"] else "No")
    for c in assessment["checks"]:
        with st.expander(
            f"{CHECK[c['status']]}  ·  {words(c['check'])}", expanded=c["status"] != "PASS"
        ):
            st.write(c["detail"])
            st.markdown("> " + c["policy_quote"].replace("\n", " "))
            st.caption(f"{c['policy_source_id']}  ·  Evidence: {', '.join(c['evidence'])}")
            for line in c["nist_text"]:
                st.write("NIST AI RMF " + line)
            if not c["nist_text"]:
                st.caption(
                    f"Mapped to NIST AI RMF {', '.join(c['nist_ids'])}. The text is hidden until "
                    "the project owner confirms the source."
                )
    st.caption(f"Checked by rules on {assessment['as_of']}, version {assessment['agent_version']}.")


def show_acceptance(item: dict[str, Any]) -> None:
    form = item["form"]
    st.markdown(f"**{words(form['control'])}** at {tier(item['tier'])}, until {form['end_date']}")
    st.write("Risk: " + form["risk"])
    st.write("Why it cannot be fixed now: " + form["reason"])
    st.write("Safeguards in place: " + form["compensating_controls"])
    st.caption(f"Business owner: {form['business_owner']}. Requested by {item['requested_by']}.")


SUBJECTS = {
    "remediation_plan": show_plan,
    "questionnaire_response": show_answers,
    "agent_assessment": show_agent,
    "risk_acceptance": show_acceptance,
}


def subject_label(record: dict[str, Any]) -> str:
    kind = record["subject_type"]
    grade = record["subject"].get("tier") or (
        record["proposed_outcome"] if kind == "risk_assessment" else None
    )
    return f"{words(kind)}  ·  {record['case_id']}" + (f"  ·  {tier(grade)}" if grade else "")


def show_subject(record: dict[str, Any]) -> None:
    if record["subject_type"] == "agent_assessment":
        st.markdown(f"**{record['subject']['agent_name']}**")
    SUBJECTS[record["subject_type"]](record["subject"])


def case_label(row: dict[str, Any]) -> str:
    return f"{row['case_id']}  ·  {row['vendor']}  ·  {tier(row['tier'])}"


# --- pages ---


def monitoring() -> None:
    st.title("Vendor monitoring")
    show_flash()
    role = st.session_state["role"]
    if role in ("risk_analyst", "grc_leader") and st.button("Run monitoring now", type="primary"):
        r = call("POST", "/monitoring/run")
        finished(
            f"Read {r['reports_read']} reports, linked {r['duplicates_linked']} duplicates, "
            f"{r['new_alerts']} new alerts."
        )
    data = call("GET", "/monitoring")
    alerts = data["alerts"]
    st.caption(f"Synthetic events and activity up to {data['as_of']}.")
    if plan := data["schedule"]:
        last, following = (
            datetime.fromisoformat(plan[k]).strftime("%d %b %Y, %H:%M UTC") if plan[k] else "never"
            for k in ("last_run", "next_run")
        )
        st.caption(f"Runs every {plan['every_hours']:g} hours. Last: {last}. Next: {following}.")
    else:
        st.caption("No schedule is on. Runs start by hand.")
    if not alerts:
        st.write("No alerts yet. Run monitoring to check for events and unusual activity.")
        return
    waiting = [a for a in alerts if a["needs_reassessment"] and not a["reassessment_case_id"]]
    a, b, c = st.columns(3)
    a.metric("Alerts", len(alerts))
    b.metric("Reassessments to open", len(waiting))
    c.metric("Unusual activity", sum(x["kind"] == "unusual_activity" for x in alerts))

    if waiting and role == "risk_analyst":
        st.subheader("Open a reassessment")
        choice = st.selectbox(
            "Alert", waiting, format_func=lambda x: f"{x['vendor']}  ·  {x['reason']}"
        )
        if st.button("Open reassessment case"):
            made = call("POST", f"/monitoring/alerts/{choice['alert_id']}/reassess")
            finished(f"Case {made['case_id']} is open. Find it on the Assessment page.")

    st.subheader("Alerts")
    table(
        {
            "First seen": [x["first_seen"] for x in alerts],
            "Vendor": [x["vendor"] for x in alerts],
            "Signal": [words(x["kind"]) for x in alerts],
            "Tier": [tier(x["tier"]) for x in alerts],
            "Reports": [max(1, len(x["event_ids"])) for x in alerts],
            "Review by": [x["review_by"] for x in alerts],
            "Reassess": [
                x["reassessment_case_id"] or ("Yes" if x["needs_reassessment"] else "No")
                for x in alerts
            ],
            "Why": [x["reason"] for x in alerts],
        }
    )

    st.subheader("Weekly activity")
    flagged = {x["vendor_id"] for x in alerts if x["kind"] == "unusual_activity"}
    order = sorted(data["vendors"], key=lambda v: (v not in flagged, data["vendors"][v]))
    vendor = st.selectbox("Vendor", order, format_func=data["vendors"].get)
    rows = call("GET", f"/monitoring/activity/{vendor}")
    for column, (key, label) in zip(
        st.columns(3),
        {"logins": "Logins", "failed_logins": "Failed logins", "data_out_gb": "Data out (GB)"}
        .items(), strict=True,
    ):  # fmt: skip
        column.plotly_chart(
            activity_chart(rows, key, label), width="stretch", config={"displayModeBar": False}
        )
    st.caption(
        "Red diamonds are weeks the model finds unusual for this vendor. They are a prompt to "
        "look, not proof of a problem."
    )


def activity_chart(rows: list[dict[str, Any]], key: str, label: str) -> go.Figure:
    odd = [r for r in rows if r["unusual"]]
    figure = go.Figure(
        [
            go.Scatter(
                x=[r["week"] for r in rows], y=[r[key] for r in rows], mode="lines",
                line={"color": LINE, "width": 2},
                hovertemplate="%{x|%d %b}: %{y:,}<extra></extra>",
            ),
            go.Scatter(
                x=[r["week"] for r in odd], y=[r[key] for r in odd], mode="markers",
                marker={"color": MARK, "size": 10, "symbol": "diamond"},
                hovertemplate="%{x|%d %b}: %{y:,}, unusual week<extra></extra>",
            ),
        ]
    )  # fmt: skip
    figure.update_layout(
        title={"text": label, "font": {"size": 14}}, height=230, showlegend=False,
        margin={"l": 0, "r": 10, "t": 35, "b": 5}, yaxis={"rangemode": "tozero"},
    )  # fmt: skip
    return figure


def agent_governance() -> None:
    st.title("AI agent governance")
    show_flash()
    st.write("Checks each agent's manifest against the AI Agent Governance Standard.")
    rows = call("GET", "/agents")

    def label(row: dict[str, Any]) -> str:
        m, done = row["manifest"], row["assessment"]
        source = "" if m["is_synthetic"] else "  ·  RiskGuard's own agent"
        state = f"{tier(done['tier'])}, {STATUS[done['state']].lower()}" if done else "Not assessed"
        return f"{m['name']}{source}  ·  {state}"

    names = [r["manifest"]["agent_id"] for r in rows]
    choice = st.selectbox(
        "Agent", range(len(rows)), format_func=lambda n: label(rows[n]), key="agent"
    )
    row, m = rows[choice], rows[choice]["manifest"]
    st.write(m["purpose"])
    st.caption(
        f"Version {m['version']}, {m['data_access']} data. Tools: "
        + ", ".join(f"{t['name']} ({words(t['action']).lower()})" for t in m["tools"])
    )
    waiting = bool(row["assessment"]) and row["assessment"]["state"] == "PENDING_REVIEW"
    if st.session_state["role"] != "risk_analyst":
        st.caption("Only a risk analyst can start an assessment.")
    elif st.button("Assess agent", type="primary", disabled=waiting):
        call("POST", f"/agents/{names[choice]}/assess")
        finished("Assessment sent for review.")
    if row["assessment"]:
        show_agent(row["assessment"])


def remediation() -> None:
    st.title("Remediation plans")
    show_flash()
    rows = call("GET", "/remediation")
    if not rows:
        st.write(
            "No confirmed gaps to plan for yet. A gap appears here once a person has approved an "
            "assessment that found one. Try rg-06c on the Assessment page."
        )
        return
    row = st.selectbox(
        "Case", rows, format_func=case_label
    )  # fmt: skip
    st.write("Confirmed gaps: " + ", ".join(words(g) for g in row["gaps"]))
    plan = row["plan"]
    waiting = bool(plan) and plan["state"] == "PENDING_REVIEW"
    if set(row["gaps"]) - set(row["closed"]):
        run_buttons(
            f"/cases/{row['case_id']}/plan", recorded=row["recorded"], waiting=waiting, key="plan"
        )
    show_stop(row["last_run"])
    if not plan:
        return
    st.subheader(f"Plan: {STATUS[plan['state']].lower()}")
    show_plan(plan)
    if plan["state"] == "APPROVED":
        check_work(row)


def check_work(row: dict[str, Any]) -> None:
    st.subheader("Check finished work")
    if row["closures"]:
        table(
            {
                "Checked": [c["checked_on"] for c in row["closures"]],
                "Control": [words(c["control"]) for c in row["closures"]],
                "Result": [CLOSURE[c["check"]["outcome"]] for c in row["closures"]],
                "Why": [c["check"]["reason"] for c in row["closures"]],
                "By": [c["verified_by"] for c in row["closures"]],
            }
        )
    if st.session_state["role"] == "auditor":
        return
    samples = call("GET", "/closure-samples")
    left, right = st.columns(2)
    control = left.selectbox("Control", row["gaps"], format_func=words)
    sample = right.selectbox("New evidence (synthetic)", list(samples), format_func=samples.get)
    if st.button("Check evidence"):
        body = {"control": control, "sample": sample}
        made = call("POST", f"/cases/{row['case_id']}/closure", body)
        finished(f"{CLOSURE[made['check']['outcome']]}: {made['check']['reason']}")


def questionnaires() -> None:
    st.title("Security questionnaires")
    show_flash()
    st.write(
        "Customers ask about Acme's security. The agent drafts answers from the approved security "
        "overview only, and leaves a question open when the overview does not cover it."
    )
    rows = call("GET", "/questionnaires")
    row = st.selectbox(
        "Questionnaire", rows, format_func=lambda r: f"{r['questionnaire_id']}  ·  {r['customer']}"
    )
    response, ident = row["response"], row["questionnaire_id"]
    waiting = bool(response) and response["state"] == "PENDING_REVIEW"
    run_buttons(
        f"/questionnaires/{ident}/answer", recorded=row["recorded"], waiting=waiting, key="answer"
    )
    show_stop(row["last_run"])
    if response:
        st.subheader(f"Answers: {STATUS[response['state']].lower()}")
        show_answers(response)
        st.caption("RiskGuard does not send anything to the customer.")
    else:
        for q in row["questions"]:
            st.text(q["text"])


def risk_acceptance() -> None:
    st.title("Risk acceptance")
    show_flash()
    st.write(
        "Accept a confirmed gap for a limited time. Every acceptance ends on its date and the "
        "risk is open again."
    )
    if st.session_state["role"] in ("risk_analyst", "risk_owner"):
        request_form()
    rows = call("GET", "/acceptances")
    if not rows:
        st.write("No acceptances yet.")
        return
    table(
        {
            "Case": [r["case_id"] for r in rows],
            "Control": [words(r["form"]["control"]) for r in rows],
            "Tier": [tier(r["tier"]) for r in rows],
            "Status": [ACCEPTANCE[r["status"]] for r in rows],
            "Ends": [r["form"]["end_date"] for r in rows],
            "Requested by": [r["requested_by"] for r in rows],
        }
    )


def request_form() -> None:
    cases = [r for r in call("GET", "/remediation") if set(r["gaps"]) - set(r["closed"])]
    if not cases:
        st.caption("Approve an assessment with a confirmed gap first.")
        return
    row = st.selectbox(
        "Case", cases, format_func=case_label
    )  # fmt: skip
    with st.form("acceptance"):
        control = st.selectbox("Gap", row["gaps"], format_func=words)
        risk = st.text_area("Risk", max_chars=1000)
        reason = st.text_area("Why it cannot be fixed now", max_chars=1000)
        safeguards = st.text_area("Safeguards in place", max_chars=1000)
        owner = st.text_input("Business owner", max_chars=200)
        end = st.date_input("End date", value=date.today() + timedelta(days=30))
        if st.form_submit_button("Send for review"):
            body = {
                "control": control, "risk": risk, "reason": reason,
                "compensating_controls": safeguards, "business_owner": owner,
                "end_date": end.isoformat(),
            }  # fmt: skip
            call("POST", f"/cases/{row['case_id']}/acceptances", body)
            finished("Acceptance request sent for review.")
