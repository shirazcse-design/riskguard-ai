"""Read-only evaluation results. Reports are read from disk; gates are recomputed once."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends, FastAPI

from riskguard.app.scope import signed_in
from riskguard.config import REPO_ROOT
from riskguard.guardrails.authorization import Action, Principal, require
from riskguard.improve.proposals import Proposals

REPORTS = {
    "experiments": "phase6b-experiments", "redteam": "phase6b-redteam",
    "judges": "phase6b-judges", "sandbox": "phase7-sandbox", "usecases": "usecases",
    "scoring": "phase2-baselines", "baselines": "phase5-baselines",
}  # fmt: skip


@lru_cache(maxsize=1)
def gate_status() -> dict[str, Any]:
    from riskguard.evals.gates import all_results, readiness
    from riskguard.evals.release import candidate

    results = all_results()
    return {
        "results": results, "beta": readiness(results, "beta"), "v1": readiness(results, "v1"),
        "candidate": candidate()["id"],
    }  # fmt: skip


def add_evaluation_routes(app: FastAPI) -> None:
    @app.get("/evaluation")
    def evaluation(user: Annotated[Principal, Depends(signed_in)]) -> dict[str, Any]:
        require(user, Action.READ_REGISTER, tenant_id=user.tenant_id, case_id=None)
        out: dict[str, Any] = {"gates": gate_status()}
        for key, name in REPORTS.items():
            path = REPO_ROOT / f"docs/reports/{name}.json"
            out[key] = json.loads(path.read_text()) if path.exists() else None
        out["proposals"] = [p.model_dump(mode="json") for p in Proposals().all()]
        return out
