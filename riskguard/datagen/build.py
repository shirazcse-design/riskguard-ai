"""Write or verify the versioned synthetic datasets.

.venv/bin/python -m riskguard.datagen.build [--check]
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Sequence
from pathlib import Path

from riskguard.config import REPO_ROOT
from riskguard.datagen.cases import build_cases, build_decoy_cases
from riskguard.datagen.finding_texts import FindingText, build_finding_texts
from riskguard.datagen.history import (
    RemediationRecord,
    TierRecord,
    build_remediation_history,
    build_tier_history,
)
from riskguard.datagen.manifests import ManifestScenario, build_manifests
from riskguard.datagen.monitoring import (
    ActivityWeek,
    VendorEvent,
    build_activity_history,
    build_vendor_activity,
    build_vendor_events,
)
from riskguard.datagen.questionnaires import QuestionnaireScenario, build_questionnaires
from riskguard.schemas.common import StrictModel
from riskguard.schemas.evaluation import CaseBundle, DatasetSplit
from riskguard.schemas.risk import CaseFile

DATA_DIR = REPO_ROOT / "data/synthetic"
DATASET_VERSION = "synthetic-v2"  # v2: tiers relabelled under risk-policy-v2

DATASETS: dict[str, tuple[type[StrictModel], Callable[[], Sequence[StrictModel]]]] = {
    "cases": (CaseBundle, build_cases),
    "decoy_cases": (CaseFile, build_decoy_cases),
    "tier_history": (TierRecord, build_tier_history),
    "remediation_history": (RemediationRecord, build_remediation_history),
    "finding_texts": (FindingText, build_finding_texts),
    "vendor_events": (VendorEvent, build_vendor_events),
    "vendor_activity": (ActivityWeek, build_vendor_activity),
    "activity_history": (ActivityWeek, build_activity_history),
    "agent_manifests": (ManifestScenario, build_manifests),
    "questionnaires": (QuestionnaireScenario, build_questionnaires),
}


def _render(name: str) -> str:
    rows = [json.dumps(r.model_dump(mode="json"), ensure_ascii=False) for r in DATASETS[name][1]()]
    return "\n".join(rows) + "\n"


def path_for(name: str) -> Path:
    return DATA_DIR / f"{name}.jsonl"


def load(name: str) -> list:
    model = DATASETS[name][0]
    return [model.model_validate_json(line) for line in path_for(name).read_text().splitlines()]


def load_cases(*, include_locked: bool = False) -> list[CaseBundle]:
    """Golden cases. Only the release command may ask for the locked test split."""
    cases = load("cases")
    if include_locked:
        return cases
    return [b for b in cases if b.scenario.split is not DatasetSplit.LOCKED_TEST]


def stale_datasets() -> list[str]:
    return [
        n for n in DATASETS if not path_for(n).exists() or path_for(n).read_text() != _render(n)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if files differ from the code")
    if parser.parse_args().check:
        stale = stale_datasets()
        print(f"Out of date: {stale}" if stale else "All datasets match the generators.")
        return bool(stale)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for name in DATASETS:
        path_for(name).write_text(_render(name))
        print(f"{name}: {len(load(name))} records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
