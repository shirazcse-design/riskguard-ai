"""Demo sign-in with four PRD personas. Not production authentication.

Anyone who can reach the API can pick a persona, so the API binds to this computer only and
refuses to start outside development and test. Production would use Entra ID.
"""

from __future__ import annotations

import secrets
import time

from riskguard.guardrails.authorization import Principal, Role

TENANT = "tenant-acme"
PERSONAS: dict[str, tuple[str, Role]] = {
    "risk_analyst-1": ("Risk analyst", Role.RISK_ANALYST),
    "risk_owner-1": ("Risk owner", Role.RISK_OWNER),
    "grc_leader-1": ("GRC leader", Role.GRC_LEADER),
    "auditor-1": ("Auditor", Role.AUDITOR),
}
SESSION_SECONDS = 8 * 3600


class Sessions:
    def __init__(self) -> None:
        self._open: dict[str, tuple[str, float]] = {}

    def start(self, persona: str) -> str:
        if persona not in PERSONAS:
            raise KeyError(persona)
        token = secrets.token_urlsafe(32)
        self._open[token] = (persona, time.time() + SESSION_SECONDS)
        return token

    def principal(self, token: str, case_ids: frozenset[str]) -> Principal | None:
        persona, expires = self._open.get(token, ("", 0.0))
        if time.time() >= expires:
            self._open.pop(token, None)
            return None
        return Principal(persona, TENANT, PERSONAS[persona][1], case_ids)
