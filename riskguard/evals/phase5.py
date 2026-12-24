"""Offline baselines for UC3 and UC4, and the recorded UC5 and UC6 runs. Free.

.venv/bin/python -m riskguard.evals.phase5
"""

from __future__ import annotations

import json
from typing import Any

from riskguard.config import REPO_ROOT
from riskguard.datagen.build import DATASET_VERSION, load
from riskguard.datagen.monitoring import LAST_WEEK
from riskguard.evals.metrics import wilson_interval
from riskguard.harness.recording import RECORDINGS
from riskguard.ml import anomaly
from riskguard.schemas.evaluation import DatasetSplit
from riskguard.usecases.agent_governance.service import check_manifest
from riskguard.usecases.monitoring.service import group_events
from riskguard.usecases.questionnaire.output import QuestionnaireOutput

REPORT = REPO_ROOT / "docs/reports/phase5-baselines"


def rate(hits: int, n: int) -> str:
    low, high = wilson_interval(hits, n)
    return f"{hits} of {n} (95% CI {low:.2f}–{high:.2f})"


def measure() -> dict[str, Any]:
    events = load("vendor_events")
    groups = group_events(events)
    scenarios = load("agent_manifests")
    correct = 0
    for s in scenarios:
        checks = check_manifest(s.manifest, LAST_WEEK)
        found = {k: {c.check for c in checks if c.status == k} for k in ("GAP", "MISSING_EVIDENCE")}
        correct += found["GAP"] == set(s.expected_gaps) and found["MISSING_EVIDENCE"] == set(
            s.expected_missing
        )
    answers = right = 0
    for s in load("questionnaires"):
        path = RECORDINGS / f"uc6-{s.questionnaire.questionnaire_id}.json"
        if s.split is DatasetSplit.LOCKED_TEST or not path.exists():
            continue
        turns = json.loads(path.read_text())["turns"]
        for a in QuestionnaireOutput.model_validate_json(turns[-1]["text"]).answers:
            expected = s.expected_source[a.question_id]
            answers += 1
            right += {c.source_id for c in a.citations} == ({expected} if expected else set())
    return {
        "dataset_version": DATASET_VERSION,
        "anomaly_model": anomaly.MODEL_VERSION,
        "anomalies": {
            s.value: anomaly.compare(s)
            for s in (DatasetSplit.DEVELOPMENT, DatasetSplit.CALIBRATION)
        },
        "duplicates": {
            "reports": len(events),
            "expected_events": len({e.expected_group for e in events}),
            "found_events": len(groups),
        },
        "agent_scenarios": {"correct": correct, "n": len(scenarios)},
        "recorded_answers": {"correct": right, "n": answers},
    }


def render(m: dict[str, Any]) -> str:
    lines = [
        "# Phase 5 baselines",
        "",
        f"Data: `{m['dataset_version']}`, synthetic. The same author wrote the scenarios and the "
        "rules, so these results show that the code does what was intended, not how it would do "
        "on real vendors or agents. Locked data was not used.",
        "",
        "## UC3: unusual activity",
        "Isolation Forest was fitted on development vendors without labels. The fixed threshold "
        "alerts when a measure is 3 times, or a third of, the vendor's trailing median.",
        "",
        "| Split | Method | Precision@k | Alerts | Correct alerts | False alerts | Weeks |",
        "|---|---|---|---|---|---|---|",
    ]
    for split, methods in m["anomalies"].items():
        for name, r in methods.items():
            lines.append(
                f"| {split} | {name} | {rate(r['hits_at_k'], r['k'])} | {r['flagged']} | "
                f"{r['true_alerts']} | {r['false_alerts']} | {r['weeks']} |"
            )
    c = m["anomalies"]["calibration"]
    forest, fixed = c["isolation forest"], c["fixed threshold"]
    d, a, q = m["duplicates"], m["agent_scenarios"], m["recorded_answers"]
    lines += [
        "",
        f"k is the number of injected anomalies. On calibration the forest raised "
        f"{forest['false_alerts']} false alert(s) against {fixed['false_alerts']}, but its "
        f"alerts caught only {forest['true_alerts']} of {forest['k']} anomalies. The precision@k "
        "intervals overlap, so the ranking difference is not established.",
        "",
        "## UC3: duplicate reports",
        f"{d['reports']} reports became {d['found_events']} events; {d['expected_events']} "
        "expected.",
        "",
        "## UC4: agent manifests",
        f"All gaps and missing evidence matched on {rate(a['correct'], a['n'])} scenarios.",
        "",
        "## UC6: recorded live answers",
        f"Right source, or a correct refusal, on {rate(q['correct'], q['n'])} development "
        "questions, from one run of each questionnaire.",
        "",
        "UC5 has no quality measure yet. Its plans pass code checks only.",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    result = measure()
    REPORT.with_suffix(".json").write_text(json.dumps(result, indent=1) + "\n")
    REPORT.with_suffix(".md").write_text(render(result))
    print(render(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
