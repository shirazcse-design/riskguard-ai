"""Labels, colors and the API client shared by the dashboard pages."""

from __future__ import annotations

import os
from typing import Any

import httpx
import streamlit as st

API = os.environ.get("RG_API_URL", "http://127.0.0.1:8600")
TIERS = ("LOW", "MODERATE", "HIGH", "CRITICAL")
# Status colors always appear with an icon and a label.
TIER_COLOR = {"LOW": "#0aac23", "MODERATE": "#fbb315", "HIGH": "#f18a59", "CRITICAL": "#dc3c3d"}
TIER_ICON = {"LOW": "🟢", "MODERATE": "🟡", "HIGH": "🟠", "CRITICAL": "🔴"}
FINDING = {
    "CONTROL_EFFECTIVE": "✅ Effective",
    "CONTROL_GAP": "❌ Gap",
    "INSUFFICIENT_EVIDENCE": "❔ Not enough evidence",
}
STATUS = {
    "NOT_ASSESSED": "Not assessed",
    "RUN_STOPPED": "Run stopped, needs a person",
    "DRAFT": "Returned for rework",
    "PENDING_REVIEW": "Waiting for review",
    "APPROVED": "Approved",
    "REJECTED": "Rejected",
    "OVERRIDDEN": "Overridden",
}
MODE = {
    "live": "Live run",
    "replay": "Replay of a recorded run",
    "scripted": "Scripted test, not a real model",
}


def words(value: str) -> str:
    return "SaaS" if value == "saas" else value.replace("_", " ").capitalize()


def tier(value: str) -> str:
    return f"{TIER_ICON[value]} {value.capitalize()}"


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the API; on failure show the reason and stop the page."""
    token = st.session_state.get("token")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        reply = httpx.request(method, API + path, json=body, headers=headers, timeout=150)
    except httpx.HTTPError:
        st.error("The RiskGuard API is not reachable. Start it with `python -m riskguard.app`.")
        st.stop()
    if reply.status_code == 401 and path != "/session":  # the API restarted
        st.session_state.pop("token", None)
        st.rerun()
    if reply.is_error:
        detail = reply.json().get("detail", "The request failed.")
        st.error(detail if isinstance(detail, str) else "Some of the input is not valid.")
        st.stop()
    return reply.json()


def show_flash() -> None:
    if message := st.session_state.pop("flash", None):
        st.success(message)


def finished(message: str) -> None:
    """Show a message after the page reloads with fresh data."""
    st.session_state["flash"] = message
    st.rerun()


def run_buttons(path: str, *, recorded: bool, waiting: bool, key: str) -> None:
    """Free replay and paid live run, for people who may start an agent."""
    if st.session_state["role"] != "risk_analyst":
        st.caption("Only a risk analyst can start the agent.")
        return
    settings = call("GET", "/overview")
    left, right = st.columns(2)
    if left.button("Replay recorded run (free)", key=f"replay-{key}", type="primary",
                   disabled=not recorded or waiting, width="stretch"):  # fmt: skip
        with st.spinner("Replaying the model, running the real tools and checks"):
            result = call("POST", path, {"mode": "replay"})
        finished("Draft ready for review." if result["draft_id"] else "The run stopped.")
    no_live = waiting or not settings["live_enabled"]
    with right.popover("Run live agent (paid)", disabled=no_live, width="stretch"):
        st.write("Calls the Foundry agent. A run costs about $0.01 and takes about 10 seconds.")
        if st.button("Confirm and run", key=f"live-{key}"):
            with st.spinner("The agent is working"):
                result = call("POST", path, {"mode": "live", "confirm_paid": True})
            finished("Draft ready for review." if result["draft_id"] else "The run stopped.")


def show_stop(run: dict[str, Any] | None) -> None:
    """Explain the latest run when it ended without a draft."""
    if run and run["draft_id"] is None:
        st.warning(f"The last run made no draft ({words(run['stop_reason'])}).")
        for problem in run["problems"]:
            st.write("- " + problem)
    elif run and run.get("use_case") == "uc6" and run["problems"]:
        st.warning("RiskGuard held an answer that failed its checks. A person must write it.")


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
