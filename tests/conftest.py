"""Shared offline fixtures. No network, no credentials, no reads of the real .env."""

from __future__ import annotations

import socket

import pytest

from riskguard.guardrails.authorization import Principal, RequestContext, Role
from riskguard.observability.audit import AuditLog

TENANT, CASE = "tenant-acme", "case-001"


def principal(role: Role, *, tenant=TENANT, cases=(CASE,), pid=None) -> Principal:
    return Principal(pid or f"{role.value}-1", tenant, role, frozenset(cases))


def context(p: Principal, case_id: str | None = CASE) -> RequestContext:
    return RequestContext(principal=p, case_id=case_id, request_id="req-1")


@pytest.fixture
def audit_log() -> AuditLog:
    return AuditLog()


@pytest.fixture(autouse=True)
def _offline(request, monkeypatch):
    """Unit tests fail loudly if anything tries to reach the network."""
    if request.node.get_closest_marker("live"):
        return

    def blocked(*args, **kwargs):
        raise RuntimeError("network access is blocked in offline tests")

    monkeypatch.setattr(socket.socket, "connect", blocked)
