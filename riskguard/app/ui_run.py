"""One page that runs all seven use cases in order.

It uses the same API as the other pages. Each button names the role it acts as and switches the
demo sign-in to it, so the API still checks every permission and nobody approves their own work.
Decisions are always a person's own click.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import streamlit as st

from riskguard.app.ui_common import (
    STATUS,
    TIERS,
    call,
    finished,
    show_run,
    show_stop,
    tier,
    words,
)
from riskguard.app.ui_usecases import (
    ACCEPTANCE,
    show_acceptance,
    show_agent,
    show_answers,
    show_plan,
    table,
)

ANALYST = "risk_analyst"
ROLE = {"risk_analyst": "Risk analyst", "risk_owner": "Risk owner", "grc_leader": "GRC leader"}
START_CASE = "rg-06c"  # has a confirmed gap, so UC5 and UC7 can follow
READY, DECIDE, DONE, BLOCKED = (
    "▶️ Ready to run", "✋ Needs your decision", "✅ Done", "🔒 Needs an approved gap",
)  # fmt: skip
NAMES = (
    "Vendor assessment", "Risk scoring", "Monitoring", "AI agent governance",
    "Remediation plan", "Questionnaire", "Risk acceptance",
)  # fmt: skip


def act(role: str, path: str, body: dict[str, Any] | None, message: str) -> Any:
    """Switch the demo sign-in to `role`, call the API as that person, then reload the page."""
    persona = next(p for p, label in call("GET", "/personas").items() if label == ROLE[role])
    session = call("POST", "/session", {"persona": persona})
    st.session_state.update(
        persona=persona, token=session["token"], role=session["role"], switch_to=persona
    )
    with st.spinner("Working"):
        result = call("POST", path, body)
    if "draft_id" in result and result["draft_id"] is None:
        message = "The run stopped without a draft. The reason is shown in the step."
    finished(message)


def card(number: int, status: str, about: str) -> Any:
    box = st.container(border=True)
    left, right = box.columns([3, 1])
    left.subheader(f"{number}. {NAMES[number - 1]}")
    right.markdown(f"**{status}**")
    box.caption(about)
    return box


def decision(record: dict[str, Any] | None, key: str) -> None:
    """Approve or reject, as the role the policy names."""
    if not record or record["state"] != "PENDING_REVIEW":
        return
    role, proposed = record["decided_by"], record["proposed_outcome"]
    path = f"/approvals/{record['subject_id']}/decision"
    verb = f"Approve as {proposed.capitalize()}" if proposed in TIERS else "Approve"
    st.markdown("**Your decision**")
    left, right = st.columns(2)
    if left.button(f"{verb} ({ROLE[role]})", key=f"yes-{key}", type="primary", width="stretch"):
        act(role, path, {"action": "APPROVE"}, "Approved and recorded in the audit trail.")
    with right.popover(f"Reject ({ROLE[role]})", width="stretch"):
        why = st.text_input("Reason (required)", key=f"why-{key}", max_chars=2000)
        if st.button("Confirm rejection", key=f"no-{key}", disabled=not why.strip()):
            act(role, path, {"action": "REJECT", "comment": why}, "Rejected and recorded.")
    st.caption("To change the tier or send it back, use the Review queue page.")


def state_of(state: str | None) -> str:
    return READY if state in (None, "DRAFT") else DECIDE if state == "PENDING_REVIEW" else DONE


def run_use_cases() -> None:
    st.title("Run all use cases")
    if message := st.session_state.pop("flash", None):
        st.toast(message)  # visible wherever the page is scrolled
    st.write(
        "Work down the page. Each button shows the role it acts as and signs you in as that role. "
        "The agents only draft; you make every decision."
    )
    cases = {r["case_id"]: r for r in call("GET", "/cases") if r["recorded"]}
    left, right = st.columns(2)
    order = sorted(cases, key=lambda c: (c != START_CASE, c))
    case_id = left.selectbox(
        "Vendor case for steps 1, 2, 5 and 7", order, key="run-case",
        format_func=lambda c: f"{c}  ·  {cases[c]['vendor']}",
    )  # fmt: skip
    live_on = call("GET", "/overview")["live_enabled"]
    live = right.radio(
        "How to run the agents in steps 1, 5 and 6", [False, True], key="run-live",
        format_func=lambda x: "Live agent (paid, about $0.01 a run)" if x else "Recorded (free)",
        disabled=not live_on, horizontal=True,
    )  # fmt: skip
    data = {
        "case": call("GET", f"/cases/{case_id}"),
        "approvals": {a["subject_id"]: a for a in call("GET", "/approvals")},
        "monitoring": call("GET", "/monitoring"), "agents": call("GET", "/agents"),
        "gaps": {r["case_id"]: r for r in call("GET", "/remediation")},
        "forms": [q for q in call("GET", "/questionnaires") if q["recorded"]],
        "accepted": [a for a in call("GET", "/acceptances") if a["case_id"] == case_id],
        "body": {"mode": "live", "confirm_paid": True} if live else {"mode": "replay"},
        "how": "live, about $0.01" if live else "recorded, free",
    }  # fmt: skip
    summary = st.container()
    states = [
        assessment(data, case_id), scoring(data, case_id), monitoring(data), agents(data),
        plan(data, case_id), questionnaire(data), acceptance(data, case_id),
    ]  # fmt: skip
    with summary:
        table({"Step": [f"{n}. {x}" for n, x in enumerate(NAMES, 1)], "Status": states})


def assessment(data: dict[str, Any], case_id: str) -> str:
    info, runs = data["case"]["summary"], data["case"]["runs"]
    record = data["approvals"].get(runs[0]["draft_id"]) if runs else None
    status = state_of(record["state"] if record else None)
    with card(1, status, "UC1. The agent reads the vendor's evidence and drafts cited findings."):
        if status != DECIDE and st.button(
            f"Assess {info['vendor']} ({ROLE[ANALYST]}; {data['how']})", key="run-1",
            type="primary" if status == READY else "secondary",
        ):  # fmt: skip
            act(ANALYST, f"/cases/{case_id}/assess", data["body"], "Assessment drafted.")
        if runs:
            with st.expander("Result", expanded=status == DECIDE):
                show_run(runs[0])
        decision(record, "1")
        if record and status == DONE:
            final = record["final_outcome"]
            st.write(f"{STATUS[record['state']]}" + (f": {tier(final)}" if final else ""))
    return status


def scoring(data: dict[str, Any], case_id: str) -> str:
    done = st.session_state.setdefault("scored", set())
    with card(
        2, DONE if case_id in done else READY,
        "UC2. Rules set the tier. The ML opinion is advisory and never lowers it.",
    ):  # fmt: skip
        if case_id not in done:
            if st.button("Score this vendor (free)", key="run-2", type="primary"):
                done.add(case_id)
                st.rerun()
            return READY
        s = data["case"]["scoring"]
        a, b, c = st.columns(3)
        a.metric("Policy score (0–100)", f"{s['heuristic']['residual']:.0f}")
        b.metric("Policy tier", tier(s["heuristic"]["tier"]))
        c.metric("ML tier (advisory)", tier(s["ml_tier"]))
        for r in s["remediation"]:
            st.write(f"- {words(r['control_family'])}: about {r['days']} days to fix (estimate)")
    return DONE


def monitoring(data: dict[str, Any]) -> str:
    alerts = data["monitoring"]["alerts"]
    status = DONE if alerts else READY
    with card(3, status, "UC3. Merges duplicate reports and flags vendors to reassess."):
        if st.button(
            f"Check all vendors ({ROLE[ANALYST]}; free)", key="run-3",
            type="secondary" if alerts else "primary",
        ):  # fmt: skip
            act(ANALYST, "/monitoring/run", None, "Monitoring finished. Alerts are up to date.")
        if alerts:
            waiting = [
                x for x in alerts if x["needs_reassessment"] and not x["reassessment_case_id"]
            ]
            a, b, c = st.columns(3)
            a.metric("Alerts", len(alerts))
            b.metric("Vendors to reassess", len({x["vendor_id"] for x in waiting}))
            c.metric("Unusual activity", sum(x["kind"] == "unusual_activity" for x in alerts))
            with st.expander("Alerts that need a reassessment"):
                table(
                    {
                        "Vendor": [x["vendor"] for x in waiting],
                        "Signal": [words(x["kind"]) for x in waiting],
                        "Reports merged": [len(x["event_ids"]) for x in waiting],
                        "Why": [x["reason"] for x in waiting],
                    }
                )
    return status


def agents(data: dict[str, Any]) -> str:
    rows = {r["manifest"]["agent_id"]: r for r in data["agents"]}
    chosen = st.session_state.get("run-agent", next(iter(rows)))
    done = rows[chosen]["assessment"]
    status = state_of(done["state"] if done else None)
    with card(4, status, "UC4. Rules check an AI agent's permissions, tests and guardrails."):
        st.selectbox(
            "AI agent", list(rows), key="run-agent",
            format_func=lambda i: rows[i]["manifest"]["name"]
            + ("" if rows[i]["manifest"]["is_synthetic"] else " (RiskGuard's own)"),
        )  # fmt: skip
        if status != DECIDE and st.button(
            f"Check this agent ({ROLE[ANALYST]}; free)", key="run-4",
            type="primary" if status == READY else "secondary",
        ):  # fmt: skip
            act(ANALYST, f"/agents/{chosen}/assess", None, "Agent checked.")
        if done:
            with st.expander("Result", expanded=status == DECIDE):
                show_agent(done)
            decision(data["approvals"].get(done["subject_id"]), "4")
    return status


def plan(data: dict[str, Any], case_id: str) -> str:
    row = data["gaps"].get(case_id)
    made = row["plan"] if row else None
    status = state_of(made["state"] if made else None) if row else BLOCKED
    with card(5, status, "UC5. The agent drafts the fix, owner and milestones. Code sets dates."):
        if not row:
            blocked(data)
            return status
        if not row["recorded"] and data["body"]["mode"] == "replay":
            st.write("This case has no recorded plan. Choose the live agent above to run it.")
        elif status != DECIDE and set(row["gaps"]) - set(row["closed"]) and st.button(
            f"Draft the plan ({ROLE[ANALYST]}; {data['how']})", key="run-5",
            type="primary" if status == READY else "secondary",
        ):  # fmt: skip
            act(ANALYST, f"/cases/{case_id}/plan", data["body"], "Plan drafted.")
        show_stop(row["last_run"])
        if made:
            with st.expander("Result", expanded=status == DECIDE):
                show_plan(made)
            decision(data["approvals"].get(made["subject_id"]), "5")
    return status


def questionnaire(data: dict[str, Any]) -> str:
    rows = {q["questionnaire_id"]: q for q in data["forms"]}
    chosen = st.session_state.get("run-form", next(iter(rows)))
    reply = rows[chosen]["response"]
    status = state_of(reply["state"] if reply else None)
    with card(6, status, "UC6. The agent answers from approved text only, or leaves it open."):
        st.selectbox(
            "Customer questionnaire", list(rows), key="run-form",
            format_func=lambda i: f"{i}  ·  {rows[i]['customer']}",
        )  # fmt: skip
        if status != DECIDE and st.button(
            f"Draft the answers ({ROLE[ANALYST]}; {data['how']})", key="run-6",
            type="primary" if status == READY else "secondary",
        ):  # fmt: skip
            act(ANALYST, f"/questionnaires/{chosen}/answer", data["body"], "Answers drafted.")
        show_stop(rows[chosen]["last_run"])
        if reply:
            with st.expander("Result", expanded=status == DECIDE):
                show_answers(reply)
            decision(data["approvals"].get(reply["subject_id"]), "6")
    return status


def acceptance(data: dict[str, Any], case_id: str) -> str:
    row, items = data["gaps"].get(case_id), data["accepted"]
    latest = items[0] if items else None
    open_gaps = [g for g in row["gaps"] if g not in row["closed"]] if row else []
    if latest and latest["status"] == "WAITING":
        status = DECIDE
    elif latest and latest["status"] == "ACTIVE":
        status = DONE
    else:
        status = READY if open_gaps else BLOCKED
    with card(7, status, "UC7. Accept a gap for a limited time. No agent takes part."):
        if status == BLOCKED:
            blocked(data)
        if status == READY:
            with st.form("run-acceptance", border=False):
                st.caption("Example text for the demo. Change it if you like.")
                gap = st.selectbox("Gap", open_gaps, format_func=words)
                risk = st.text_input("Risk", "The confirmed gap could allow unauthorized access.")
                why = st.text_input("Why not now", "The vendor's fix ships next quarter.")
                safe = st.text_input("Safeguards", "Extra monitoring until the fix is in place.")
                owner = st.text_input("Business owner", "Head of Infrastructure")
                end = st.date_input("End date", date.today() + timedelta(days=30))
                sent = st.form_submit_button(
                    f"Request acceptance ({ROLE[ANALYST]}; free)", type="primary"
                )
            if sent:
                body = {
                    "control": gap, "risk": risk, "reason": why, "compensating_controls": safe,
                    "business_owner": owner, "end_date": end.isoformat(),
                }  # fmt: skip
                act(ANALYST, f"/cases/{case_id}/acceptances", body, "Acceptance requested.")
        if latest:
            show_acceptance(latest)
            st.write("Status: " + ACCEPTANCE[latest["status"]])
            decision(data["approvals"].get(latest["subject_id"]), "7")
    return status


def blocked(data: dict[str, Any]) -> None:
    runs = data["case"]["runs"]
    record = data["approvals"].get(runs[0]["draft_id"]) if runs else None
    if record and record["final_outcome"]:
        st.write("This vendor has no open confirmed gap. Choose rg-06c or rg-20c at the top.")
    else:
        st.write("Run step 1 and approve it first. This step needs a confirmed gap.")
