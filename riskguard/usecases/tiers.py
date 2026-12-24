"""What people have decided about a case, shared by the use cases that build on UC1."""

from __future__ import annotations

import json
from typing import Any

from riskguard.schemas.review import ApprovalRecord
from riskguard.schemas.risk import RiskTier
from riskguard.store import Store
from riskguard.usecases.scoring.service import score_case


def assessments(store: Store, tenant_id: str, case_id: str | None = None) -> list[dict[str, Any]]:
    """UC1 runs, newest first."""
    runs = [json.loads(b) for b in store.list_runs(tenant_id, case_id)]
    return [r for r in runs if r.get("use_case", "uc1") == "uc1"]


def decided_assessment(
    store: Store, tenant_id: str, case_id: str
) -> tuple[dict[str, Any], ApprovalRecord] | None:
    """The latest assessment a person approved or overrode."""
    for run in assessments(store, tenant_id, case_id):
        record = store.get_approval(tenant_id, run["draft_id"]) if run["draft_id"] else None
        if record and record.final_outcome:
            return run, record
    return None


def vendor_tiers(store: Store, tenant_id: str) -> dict[str, RiskTier]:
    """Each vendor's highest current tier: decided where possible, otherwise proposed."""
    tiers: dict[str, RiskTier] = {}
    for file in store.list_cases(tenant_id):
        decided = decided_assessment(store, tenant_id, file.case.case_id)
        tier = RiskTier(decided[1].final_outcome) if decided else score_case(file).proposed_tier
        known = tiers.get(file.vendor.vendor_id, tier)
        tiers[file.vendor.vendor_id] = max(tier, known, key=lambda t: t.rank)
    return tiers
