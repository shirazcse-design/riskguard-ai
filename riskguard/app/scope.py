"""Who is calling and what they may open, and case intake. Shared by all routes."""

from __future__ import annotations

from typing import Annotated
from uuid import uuid4

from fastapi import Header, HTTPException, Request
from pydantic import Field

from riskguard.app.auth import TENANT
from riskguard.guardrails.authorization import Principal
from riskguard.schemas.common import StrictModel
from riskguard.schemas.risk import CaseFile, CaseScope
from riskguard.store import Store


class CaseScopeRequest(StrictModel):
    """Case intake (RG-01). Tenant, requester and evidence come from the server."""

    title: str = Field(min_length=3, max_length=200)
    scope: CaseScope


def signed_in(request: Request, authorization: Annotated[str, Header()] = "") -> Principal:
    state = request.app.state
    principal = state.sessions.principal(
        authorization.removeprefix("Bearer "), state.store.scope_ids(TENANT)
    )
    if principal is None:
        raise HTTPException(401, "sign in first")
    return principal


def new_case_from(store: Store, user: Principal, body: CaseScopeRequest) -> str:
    """A new case for a known vendor, using the evidence already on file."""
    known = [
        f for f in store.list_cases(user.tenant_id) if f.vendor.vendor_id == body.scope.vendor_id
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
    case = source.case.model_copy(
        update={
            "case_id": case_id, "title": body.title, "scope": body.scope,
            "requested_by": user.principal_id,
        }
    )  # fmt: skip
    store.add_case(
        CaseFile(
            as_of=source.as_of, vendor=source.vendor, history=source.history, case=case,
            evidence=evidence,
        )
    )  # fmt: skip
    return case_id
