"""HTTP API. Every request is scoped by the signed-in principal, never by request fields.

.venv/bin/python -m riskguard.app        # API and dashboard together
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from riskguard.app.auth import PERSONAS, TENANT, Sessions
from riskguard.config import Settings
from riskguard.guardrails.approval import IllegalTransitionError, ReviewInputError
from riskguard.guardrails.authorization import (
    Action,
    AuthorizationError,
    Principal,
    RequestContext,
    authorize,
    require,
)
from riskguard.harness.recording import load_recording, recorded_cases
from riskguard.mcp.server import agent_context
from riskguard.mcp.tools import RunSession
from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.rag.retrieval import RagService
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.review import ReviewAction
from riskguard.schemas.risk import CaseFile, CaseScope, RiskTier
from riskguard.store import Store
from riskguard.usecases.acceptance.decisions import decide, deciding_role
from riskguard.usecases.assessment.service import AlreadyInReview, AssessmentResult, assess_vendor
from riskguard.usecases.scoring.service import score_case

# Runs one live, paid assessment: (session factory input) -> result.
LiveRunner = Callable[[str, Store, str], AssessmentResult]


class SignIn(StrictModel):
    persona: str


class NewCase(StrictModel):
    """Case intake (RG-01). Tenant, requester and evidence come from the server."""

    title: str = Field(min_length=3, max_length=200)
    scope: CaseScope


class RunRequest(StrictModel):
    mode: Literal["replay", "live"] = "replay"
    confirm_paid: bool = False


class Decision(StrictModel):
    action: Literal["APPROVE", "REJECT", "OVERRIDE", "RETURN_FOR_REWORK"]
    comment: str | None = Field(default=None, max_length=2000)
    override_outcome: RiskTier | None = None


def signed_in(request: Request, authorization: Annotated[str, Header()] = "") -> Principal:
    state = request.app.state
    cases = frozenset(f.case.case_id for f in state.store.list_cases(TENANT))
    principal = state.sessions.principal(authorization.removeprefix("Bearer "), cases)
    if principal is None:
        raise HTTPException(401, "sign in first")
    return principal


User = Annotated[Principal, Depends(signed_in)]


def create_app(
    store: Store,
    rag: RagService,
    *,
    settings: Settings | None = None,
    live: LiveRunner | None = None,
    tracer: Tracer | None = None,
    spend: Callable[[], dict[str, float]] | None = None,
) -> FastAPI:
    settings = settings or Settings(_env_file=None)
    if settings.environment not in ("development", "test"):
        raise RuntimeError("persona sign-in is for local demos only")
    app = FastAPI(title="RiskGuard AI", docs_url="/docs")
    sessions, tracer = Sessions(), tracer or NoopTracer()
    app.state.sessions, app.state.store = sessions, store

    def allow(user: Principal, action: Action, case_id: str | None = None) -> None:
        require(user, action, tenant_id=user.tenant_id, case_id=case_id)

    def case_or_404(user: Principal, case_id: str) -> CaseFile:
        file = store.get_case(user.tenant_id, case_id)
        if file is None:  # the same answer for a missing case and another tenant's case
            raise HTTPException(404, "case not found")
        return file

    @app.exception_handler(AuthorizationError)
    def _denied(_: Request, exc: AuthorizationError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 403)

    @app.exception_handler(IllegalTransitionError)
    def _conflict(_: Request, exc: IllegalTransitionError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(AlreadyInReview)
    def _waiting(_: Request, exc: AlreadyInReview) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(ReviewInputError)
    def _invalid(_: Request, exc: ReviewInputError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 422)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/personas")
    def personas() -> dict[str, str]:
        return {key: label for key, (label, _) in PERSONAS.items()}

    @app.post("/session")
    def sign_in(body: SignIn) -> dict[str, str]:
        if body.persona not in PERSONAS:
            raise HTTPException(401, "unknown persona")
        label, role = PERSONAS[body.persona]
        return {"token": sessions.start(body.persona), "role": role.value, "label": label}

    def summary(file: CaseFile) -> dict[str, Any]:
        score = score_case(file)
        approvals = store.list_approvals(file.case.tenant_id, file.case.case_id)
        runs = store.list_runs(file.case.tenant_id, file.case.case_id)
        latest = json.loads(runs[0]) if runs else None
        record = next((a for a in approvals if latest and a.subject_id == latest["draft_id"]), None)
        # The latest draft's findings, or the rules alone before an assessment.
        statuses = (
            [f["status"] for f in latest["findings"]]
            if record
            else [o.status.value for o in score.controls]
        )
        tier = score.proposed_tier.value
        if record:
            tier = record.final_outcome or record.proposed_outcome
        return {
            "case_id": file.case.case_id,
            "title": file.case.title,
            "vendor": file.vendor.name,
            "vendor_id": file.vendor.vendor_id,
            "category": file.vendor.category.value,
            "data_sensitivity": file.vendor.data_sensitivity.value,
            "criticality": file.vendor.criticality.value,
            "score": round(score.heuristic.residual, 1),
            "tier": tier,
            "tier_status": "decided" if record and record.final_outcome else "proposed",
            "open_gaps": statuses.count("CONTROL_GAP"),
            "unresolved": statuses.count("INSUFFICIENT_EVIDENCE"),
            "status": record.state.value if record
            else ("RUN_STOPPED" if latest else "NOT_ASSESSED"),
            "recorded": file.case.case_id in recorded_cases("uc1"),
        }  # fmt: skip

    @app.get("/cases")
    def cases(user: User) -> list[dict[str, Any]]:
        allow(user, Action.READ_REGISTER)
        return [summary(f) for f in store.list_cases(user.tenant_id)]

    @app.get("/cases/{case_id}")
    def case(case_id: Identifier, user: User) -> dict[str, Any]:
        file = case_or_404(user, case_id)
        allow(user, Action.READ_EVIDENCE, case_id)
        return {
            "summary": summary(file),
            "file": file.model_dump(mode="json"),
            "stale_evidence": [e.evidence_id for e in file.evidence if e.is_stale(file.as_of)],
            "scoring": score_case(file).model_dump(mode="json"),
            "runs": [json.loads(r) for r in store.list_runs(user.tenant_id, case_id)],
        }

    @app.post("/cases", status_code=201)
    def create_case(body: NewCase, user: User) -> dict[str, str]:
        allow(user, Action.CREATE_CASE)
        known = [
            f
            for f in store.list_cases(user.tenant_id)
            if f.vendor.vendor_id == body.scope.vendor_id
        ]
        if not known:
            raise HTTPException(422, "unknown vendor")
        source, case_id = known[-1], f"case-{uuid4().hex[:8]}"
        wanted = set(body.scope.control_families)
        evidence = [
            e.model_copy(update={"case_id": case_id})
            for e in source.evidence
            if wanted & set(e.control_families)
        ]
        file = CaseFile(
            as_of=source.as_of,
            vendor=source.vendor,
            history=source.history,
            case=source.case.model_copy(
                update={
                    "case_id": case_id,
                    "title": body.title,
                    "scope": body.scope,
                    "requested_by": user.principal_id,
                }
            ),
            evidence=evidence,
        )
        store.add_case(file)
        return {"case_id": case_id}

    @app.post("/cases/{case_id}/assess")
    def assess(case_id: Identifier, body: RunRequest, user: User) -> dict[str, Any]:
        case_or_404(user, case_id)
        allow(user, Action.RUN_AGENT, case_id)
        if body.mode == "live":
            if live is None:
                raise HTTPException(503, "live runs are not configured")
            if not body.confirm_paid:
                raise HTTPException(422, "a live run is paid and must be confirmed")
            return live(case_id, store, user.principal_id).model_dump(mode="json")
        found = load_recording("uc1", case_id)
        if found is None:
            raise HTTPException(404, "no recorded run for this case")
        model, info = found
        session = RunSession(agent_context(user.tenant_id, case_id), store, rag)
        result = assess_vendor(
            model, session, agent_version=info["agent_version"],
            requested_by=user.principal_id, mode="replay",
        )  # fmt: skip
        return result.model_dump(mode="json")

    @app.get("/approvals")
    def approvals(user: User) -> list[dict[str, Any]]:
        allow(user, Action.READ_REGISTER)
        return [
            {**a.model_dump(mode="json"), "decided_by": deciding_role(a).value}
            for a in store.list_approvals(user.tenant_id)
        ]

    @app.post("/approvals/{subject_id}/decision")
    def decision(subject_id: Identifier, body: Decision, user: User) -> dict[str, Any]:
        record = store.get_approval(user.tenant_id, subject_id)
        if record is None:
            raise HTTPException(404, "draft not found")
        context = RequestContext(user, record.case_id, f"req-{uuid4().hex[:8]}")
        updated = decide(
            store, context, subject_id, ReviewAction(body.action),
            comment=body.comment,
            override_outcome=body.override_outcome.value if body.override_outcome else None,
            tracer=tracer,
        )  # fmt: skip
        return updated.model_dump(mode="json")

    @app.get("/runs")
    def runs(user: User) -> list[dict[str, Any]]:
        allow(user, Action.READ_REGISTER)
        return [json.loads(r) for r in store.list_runs(user.tenant_id)]

    @app.get("/audit")
    def audit(user: User, limit: int = 200) -> dict[str, Any]:
        allow(user, Action.READ_AUDIT_LOG)
        events = [e for e in store.audit.events if e.tenant_id == user.tenant_id]
        try:
            store.audit.verify()
            intact = True
        except Exception:
            intact = False
        shown = events[-max(1, min(limit, 1000)) :]
        return {"chain_intact": intact, "events": [e.model_dump(mode="json") for e in shown[::-1]]}

    @app.get("/overview")
    def overview(user: User) -> dict[str, Any]:
        allow(user, Action.READ_REGISTER)
        rows = [summary(f) for f in store.list_cases(user.tenant_id)]
        pending = [a for a in store.list_approvals(user.tenant_id) if a.state == "PENDING_REVIEW"]
        return {
            "cases": len(rows),
            "vendors": len({r["vendor_id"] for r in rows}),
            "by_tier": {t.value: Counter(r["tier"] for r in rows)[t.value] for t in RiskTier},
            "open_gaps": sum(r["open_gaps"] for r in rows),
            "unresolved": sum(r["unresolved"] for r in rows),
            "pending": len(pending),
            "spend": spend() if spend else None,
            "can_run_agent": authorize(
                user, Action.RUN_AGENT, tenant_id=user.tenant_id, case_id=rows[0]["case_id"]
            ).allowed if rows else False,
            "live_enabled": live is not None,
            "as_of": datetime.now().astimezone().isoformat(),
        }  # fmt: skip

    return app
