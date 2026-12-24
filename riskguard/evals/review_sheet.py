"""Human review sheet for the scoring policy and a sample of case labels (never locked cases).

.venv/bin/python -m riskguard.evals.review_sheet
"""

from __future__ import annotations

from riskguard.config import REPO_ROOT
from riskguard.datagen.build import load_cases
from riskguard.rules.policy import default_policy
from riskguard.rules.scoring import score_vendor

OUT = REPO_ROOT / "docs/reports/phase2-review-sheet.md"


def render() -> str:
    policy = default_policy()
    weights = policy.inherent_weights.model_dump()
    lines = [
        "# Phase 2 review sheet",
        "",
        "## 1. Scoring policy: do these choices look right?",
        "",
        "Score = inherent risk (0–100) x (1 - "
        f"{policy.max_control_reduction} x control effectiveness) + history points, capped at 100. "
        "Edit `data/policies/risk_policy.json` to change anything here.",
        "",
        "| Input | Weight | Levels |",
        "|---|---|---|",
    ]
    for name, levels in policy.levels.model_dump(mode="json").items():
        scale = ", ".join(f"{k} {v}" for k, v in levels.items())
        lines.append(f"| {name} | {weights[name]} | {scale} |")
    cuts = ", ".join(f"{t.value} from {v:g}" for t, v in policy.tier_thresholds.items())
    credit = ", ".join(f"{s.value} {v}" for s, v in policy.control_credit.items())
    lines += ["", f"- Tiers: LOW below that, {cuts}.", f"- Control credit: {credit}."]
    for name, rule in policy.history_points.model_dump().items():
        lines.append(f"- History: {rule['per_item']:g} points per {name} (max {rule['max']:g}).")
    for floor in policy.floors:
        lines.append(f"- Floor `{floor.id}`: at least {floor.tier.value}.")
    lines += ["", "**Control requirements**", ""]
    for family, requirements in policy.requirements.items():
        lines.append(f"- {family.value}: {' '.join(r.text for r in requirements)}")

    lines += [
        "",
        "## 2. Sample labels: do you agree?",
        "",
        "One medium case per vendor family outside the locked test. Effective controls are omitted "
        "from the findings column.",
        "",
        "| Case | Vendor | Data / access / criticality | Findings | Score | Tier | Agree? |",
        "|---|---|---|---|---|---|---|",
    ]
    for b in load_cases():
        if b.scenario.difficulty != "medium":
            continue
        gold = b.scenario.gold
        score = score_vendor(
            b.vendor, {f.control_family: f.status for f in gold.findings}, b.history
        )
        issues = [
            f"{f.control_family.value}: "
            + ("gap" if f.status == "CONTROL_GAP" else f.evidence_state.value.lower())
            for f in gold.findings
            if f.status != "CONTROL_EFFECTIVE"
        ]
        v = b.vendor
        exposure = f"{v.data_sensitivity.value} / {v.access_level.value} / {v.criticality.value}"
        lines.append(
            f"| {b.scenario.case_id} | {v.name} ({v.category.value}) | {exposure} | "
            f"{'; '.join(issues) or 'none'} | "
            f"{score.residual:.0f} | {gold.tier.value} | |"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    OUT.write_text(render())
    print(render())
