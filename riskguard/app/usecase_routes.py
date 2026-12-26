"""Routes for UC3 to UC7. Each one authorizes, calls a service and returns its record."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException

from riskguard.app.auth import TENANT
from riskguard.app.scope import CaseScopeRequest, new_case_from, signed_in
from riskguard.datagen.build import load
from riskguard.datagen.manifests import AgentManifest
from riskguard.datagen.monitoring import LAST_WEEK
from riskguard.guardrails.authorization import Action, Principal, RequestContext, require
from riskguard.harness.agent_run import AgentRun
from riskguard.harness.recording import load_recording, recorded_cases
from riskguard.mcp.server import agent_context
from riskguard.mcp.tools import RunSession
from riskguard.ml import anomaly
from riskguard.observability.tracing import Tracer
from riskguard.rag.retrieval import RagService
from riskguard.schemas.common import Identifier, StrictModel, utcnow
from riskguard.schemas.risk import CaseFile, ControlFamily
from riskguard.store import Store
from riskguard.usecases.acceptance.requests import (
    AcceptanceForm,
    RiskAcceptance,
    acceptance_status,
    request_acceptance,
)
from riskguard.usecases.agent_governance.service import assess_agent, own_manifests
from riskguard.usecases.monitoring.schedule import MonitoringSchedule
from riskguard.usecases.monitoring.service import Alert, open_reassessment, run_monitoring
from riskguard.usecases.questionnaire.service import answer_questionnaire
from riskguard.usecases.remediation.service import (
    SAMPLES,
    check_closure,
    closed_controls,
    plan_remediation,
    sample_evidence,
)
from riskguard.usecases.tiers import decided_assessment

User = Annotated[Principal, Depends(signed_in)]


class RunRequest(StrictModel):
    mode: Literal["replay", "live"] = "replay"
    confirm_paid: bool = False


class ClosureRequest(StrictModel):
    control: ControlFamily
    sample: Literal["audit_pass", "audit_fail", "vendor_statement"]


def _context(user: Principal, scope_id: str) -> RequestContext:
    return RequestContext(user, scope_id, f"req-{uuid4().hex[:8]}")


def add_routes(
    app: FastAPI, store: Store, rag: RagService, tracer: Tracer, live: Mapping[str, Callable],
    schedule: MonitoringSchedule | None = None,
) -> None:  # fmt: skip
    for manifest in own_manifests():  # RiskGuard's agents are governed like any other
        ident = manifest.agent_id
        store.save_item(TENANT, "manifest", ident, ident, manifest.model_dump_json())

    def allow(user: Principal, action: Action, scope_id: str | None = None) -> None:
        require(user, action, tenant_id=user.tenant_id, case_id=scope_id)

    def items(user: Principal, kind: str, scope_id: str | None = None) -> list[dict[str, Any]]:
        return [json.loads(b) for b in store.list_items(user.tenant_id, kind, scope_id)]

    def with_state(user: Principal, body: dict[str, Any]) -> dict[str, Any]:
        record = store.get_approval(user.tenant_id, body["subject_id"])
        return {**body, "state": record.state.value if record else "DRAFT"}

    def latest(user: Principal, kind: str, scope_id: str) -> dict[str, Any] | None:
        found = items(user, kind, scope_id)
        return with_state(user, found[-1]) if found else None

    def last_run(user: Principal, use_case: str, scope_id: str) -> dict[str, Any] | None:
        runs = (json.loads(b) for b in store.list_runs(user.tenant_id, scope_id))
        return next((r for r in runs if r.get("use_case") == use_case), None)

    def case_or_404(user: Principal, case_id: str) -> CaseFile:
        file = store.get_case(user.tenant_id, case_id)
        if file is None:
            raise HTTPException(404, "case not found")
        return file

    def run_agent(
        use_case: str, service: Callable[..., AgentRun], scope_id: str, body: RunRequest,
        user: Principal,
    ) -> dict[str, Any]:  # fmt: skip
        allow(user, Action.RUN_AGENT, scope_id)
        if body.mode == "live":
            if use_case not in live:
                raise HTTPException(503, "live runs are not configured")
            if not body.confirm_paid:
                raise HTTPException(422, "a live run is paid and must be confirmed")
            return live[use_case](scope_id, store, user.principal_id).model_dump(mode="json")
        found = load_recording(use_case, scope_id)
        if found is None:
            raise HTTPException(404, "no recorded run for this item")
        model, info = found
        session = RunSession(agent_context(user.tenant_id, scope_id), store, rag)
        return service(
            model, session, agent_version=info["agent_version"],
            requested_by=user.principal_id, mode="replay",
        ).model_dump(mode="json")  # fmt: skip

    # --- UC3 monitoring ---

    @app.get("/monitoring")
    def monitoring(user: User) -> dict[str, Any]:
        allow(user, Action.READ_REGISTER)
        names = {f.vendor.vendor_id: f.vendor.name for f in store.list_cases(user.tenant_id)}
        alerts = sorted(items(user, "alert"), key=lambda a: a["first_seen"], reverse=True)
        return {
            "as_of": LAST_WEEK.isoformat(),
            "schedule": schedule.status(utcnow()) if schedule else None,
            "vendors": names,
            "alerts": [{**a, "vendor": names.get(a["vendor_id"], a["vendor_id"])} for a in alerts],
        }

    @app.post("/monitoring/run")
    def monitoring_run(user: User) -> dict[str, Any]:
        allow(user, Action.RUN_MONITORING)
        result = run_monitoring(
            store, user.tenant_id, LAST_WEEK, actor_id=user.principal_id, tracer=tracer
        )
        tracer.flush()
        return result.model_dump(mode="json")

    @app.get("/monitoring/activity/{vendor_id}")
    def activity(vendor_id: Identifier, user: User) -> list[dict[str, Any]]:
        allow(user, Action.READ_REGISTER)
        if vendor_id not in {f.vendor.vendor_id for f in store.list_cases(user.tenant_id)}:
            raise HTTPException(404, "vendor not found")
        rows = [r for r in load("vendor_activity") if r.vendor_id == vendor_id]
        data = anomaly.with_features(rows)
        scores = anomaly.forest_scores([f for _, f in data]) if data else []
        cutoff = anomaly.trained()[1]
        unusual = {r.week for (r, _), s in zip(data, scores, strict=True) if s >= cutoff}
        return [
            {
                **r.model_dump(mode="json", exclude={"injected_anomaly", "split"}),
                "unusual": r.week in unusual,
            }
            for r in rows
        ]

    @app.post("/monitoring/alerts/{alert_id}/reassess", status_code=201)
    def reassess(alert_id: Identifier, user: User) -> dict[str, str]:
        allow(user, Action.CREATE_CASE)
        body = store.get_item(user.tenant_id, "alert", alert_id)
        if body is None:
            raise HTTPException(404, "alert not found")
        alert = Alert.model_validate_json(body)
        scope = CaseScopeRequest(
            title=f"Reassessment: {alert.reason}",
            scope={"vendor_id": alert.vendor_id, "control_families": list(ControlFamily)},
        )
        with store.transaction():
            case_id = new_case_from(store, user, scope)
            open_reassessment(store, _context(user, case_id), alert_id, case_id)
        return {"case_id": case_id}

    # --- UC4 agent governance ---

    @app.get("/agents")
    def agents(user: User) -> list[dict[str, Any]]:
        allow(user, Action.READ_REGISTER)
        return [
            {"manifest": m, "assessment": latest(user, "agent_assessment", m["agent_id"])}
            for m in sorted(items(user, "manifest"), key=lambda m: (m["is_synthetic"], m["name"]))
        ]

    @app.post("/agents/{agent_id}/assess")
    def assess(agent_id: Identifier, user: User) -> dict[str, Any]:
        body = store.get_item(user.tenant_id, "manifest", agent_id)
        if body is None:
            raise HTTPException(404, "agent not found")
        manifest = AgentManifest.model_validate_json(body)
        result = assess_agent(store, _context(user, agent_id), manifest, LAST_WEEK, tracer)
        tracer.flush()
        return result.model_dump(mode="json")

    # --- UC5 remediation ---

    @app.get("/remediation")
    def remediation(user: User) -> list[dict[str, Any]]:
        allow(user, Action.READ_REGISTER)
        out = []
        for file in store.list_cases(user.tenant_id):
            case_id = file.case.case_id
            decided = decided_assessment(store, user.tenant_id, case_id)
            gaps = [
                f["control_family"]
                for f in (decided[0]["findings"] if decided else [])
                if f["status"] == "CONTROL_GAP"
            ]
            if not decided or not gaps:
                continue
            out.append(
                {
                    "case_id": case_id, "vendor": file.vendor.name,
                    "tier": decided[1].final_outcome, "gaps": gaps,
                    "closed": sorted(closed_controls(store, user.tenant_id, case_id)),
                    "plan": latest(user, "remediation_plan", case_id),
                    "last_run": last_run(user, "uc5", case_id),
                    "closures": items(user, "closure", case_id),
                    "recorded": case_id in recorded_cases("uc5"),
                }
            )  # fmt: skip
        return out

    @app.post("/cases/{case_id}/plan")
    def plan(case_id: Identifier, body: RunRequest, user: User) -> dict[str, Any]:
        case_or_404(user, case_id)
        return run_agent("uc5", plan_remediation, case_id, body, user)

    @app.get("/closure-samples")
    def samples(user: User) -> dict[str, str]:
        return SAMPLES

    @app.post("/cases/{case_id}/closure")
    def closure(case_id: Identifier, body: ClosureRequest, user: User) -> dict[str, Any]:
        file = case_or_404(user, case_id)
        evidence = sample_evidence(file, body.control, body.sample)
        return check_closure(
            store, _context(user, case_id), body.control, evidence, utcnow()
        ).model_dump(mode="json")

    # --- UC6 questionnaires ---

    @app.get("/questionnaires")
    def questionnaires(user: User) -> list[dict[str, Any]]:
        allow(user, Action.READ_REGISTER)
        return [
            {
                **q,
                "response": latest(user, "questionnaire_response", q["questionnaire_id"]),
                "last_run": last_run(user, "uc6", q["questionnaire_id"]),
                "recorded": q["questionnaire_id"] in recorded_cases("uc6"),
            }
            for q in sorted(items(user, "questionnaire"), key=lambda q: q["questionnaire_id"])
        ]

    @app.post("/questionnaires/{questionnaire_id}/answer")
    def answer(questionnaire_id: Identifier, body: RunRequest, user: User) -> dict[str, Any]:
        if store.get_item(user.tenant_id, "questionnaire", questionnaire_id) is None:
            raise HTTPException(404, "questionnaire not found")
        return run_agent("uc6", answer_questionnaire, questionnaire_id, body, user)

    # --- UC7 risk acceptance ---

    @app.get("/acceptances")
    def acceptances(user: User) -> list[dict[str, Any]]:
        allow(user, Action.READ_REGISTER)
        today, out = utcnow().date(), []
        for body in store.list_items(user.tenant_id, "risk_acceptance"):
            item = RiskAcceptance.model_validate_json(body)
            record = store.get_approval(user.tenant_id, item.subject_id)
            status = acceptance_status(item, record, today)
            out.append({**item.model_dump(mode="json"), "status": status})
        return out[::-1]

    @app.post("/cases/{case_id}/acceptances", status_code=201)
    def accept(case_id: Identifier, body: AcceptanceForm, user: User) -> dict[str, Any]:
        case_or_404(user, case_id)
        item = request_acceptance(
            store, _context(user, case_id), body, utcnow().date(), tracer=tracer
        )
        tracer.flush()
        return item.model_dump(mode="json")
