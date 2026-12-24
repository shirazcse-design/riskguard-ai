"""Phase 2 baselines: rules coverage, tier model, remediation regression, text classification.

    .venv/bin/python -m riskguard.evals.phase2                  # offline; reuses saved paid output
    .venv/bin/python -m riskguard.evals.phase2 --paid           # estimate only
    .venv/bin/python -m riskguard.evals.phase2 --paid --confirm-paid

Models are chosen on development data and compared on the calibration split. The locked test
split is never loaded into a metric here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

from riskguard.config import REPO_ROOT, get_settings
from riskguard.datagen.build import DATASET_VERSION, load, load_cases, path_for
from riskguard.evals.metrics import classification_report, wilson_interval
from riskguard.ml import remediation_model, text_classifier, tier_model
from riskguard.rules.engine import assess_control
from riskguard.rules.policy import default_policy
from riskguard.schemas.evaluation import DatasetSplit
from riskguard.schemas.risk import RiskTier, apply_tier_floor

PAID_FILE = REPO_ROOT / "data/eval/phase2_paid_predictions.json"
REPORT = REPO_ROOT / "docs/reports/phase2-baselines"
DEV, CAL, LOCKED = DatasetSplit


def texts_hash() -> str:
    return hashlib.sha256(path_for("finding_texts").read_bytes()).hexdigest()


def split_of(name: str, split: DatasetSplit) -> list:
    return [r for r in load(name) if r.split is split]


def bootstrap_ci(
    groups: Sequence[str], metric: Callable[[np.ndarray], float], rounds: int = 500
) -> list[float]:
    """95% interval, resampling whole vendors so repeated records are not treated as independent."""
    rng = np.random.default_rng(11)
    index: dict[str, list[int]] = {}
    for i, group in enumerate(groups):
        index.setdefault(group, []).append(i)
    names = sorted(index)
    values = [
        metric(np.array([i for g in rng.choice(names, len(names)) for i in index[g]]))
        for _ in range(rounds)
    ]
    return [round(float(v), 3) for v in np.percentile(values, [2.5, 97.5])]


def fast_macro_f1(gold: np.ndarray, predicted: np.ndarray, n_labels: int) -> float:
    """Macro F1 over the classes present in gold, from integer codes."""
    table = np.bincount(gold * n_labels + predicted, minlength=n_labels**2)
    table = table.reshape(n_labels, n_labels)
    support, claimed, hits = table.sum(1), table.sum(0), table.diagonal()
    present = support > 0
    return float((2 * hits[present] / (support + claimed)[present]).mean())


def rules_section() -> dict[str, Any]:
    counts: Counter[str] = Counter()
    for bundle in load_cases():
        if bundle.scenario.split is not DEV:
            continue
        gold = {g.control_family: g for g in bundle.scenario.gold.findings}
        for family in bundle.case.scope.control_families:
            out = assess_control(bundle.case, family, bundle.evidence, bundle.scenario.as_of)
            if out.finding is None:
                counts["escalated"] += 1
            elif (out.finding.status, out.finding.evidence_state) == (
                gold[family].status,
                gold[family].evidence_state,
            ):
                counts["correct"] += 1
            else:
                counts["wrong"] += 1
    return {
        "split": "development",
        "n_controls": counts.total(),
        **counts,
        "wrong": counts["wrong"],
    }


def tier_section() -> dict[str, Any]:
    cal = split_of("tier_history", CAL)
    name, model = tier_model.trained()
    gold = np.array([r.tier.value for r in cal])
    heuristic = [tier_model.heuristic_tier(r) for r in cal]
    ml = [RiskTier(t) for t in model.predict([tier_model.record_features(r) for r in cal])]
    arms = {
        "heuristic": heuristic,
        f"ml ({name})": ml,
        "combined (higher of the two)": [
            apply_tier_floor(h, m) for h, m in zip(heuristic, ml, strict=True)
        ],
    }
    groups = [r.vendor_id for r in cal]
    codes = np.array([r.tier.rank for r in cal])
    high = [i for i, r in enumerate(cal) if r.tier.rank >= RiskTier.HIGH.rank]
    out = {}
    for arm, tiers in arms.items():
        predicted = np.array([t.value for t in tiers])
        report = classification_report(list(gold), list(predicted), tier_model.TIERS)

        ranks = np.array([t.rank for t in tiers])

        def macro_f1(idx: np.ndarray, _p: np.ndarray = ranks) -> float:
            return fast_macro_f1(codes[idx], _p[idx], len(tier_model.TIERS))

        caught = sum(tiers[i].rank >= RiskTier.HIGH.rank for i in high)
        out[arm] = {
            "macro_f1": report.macro_f1,
            "macro_f1_ci95": bootstrap_ci(groups, macro_f1),
            "accuracy": report.accuracy,
            "high_risk_recall": caught / len(high),
            "high_risk_recall_ci95": wilson_interval(caught, len(high)),
            "high_risk_caught": caught,
            "too_low": sum(t.rank < r.tier.rank for t, r in zip(tiers, cal, strict=True)),
            "too_high": sum(t.rank > r.tier.rank for t, r in zip(tiers, cal, strict=True)),
            "per_class": {
                c.label: {"n": c.support, "precision": c.precision, "recall": c.recall}
                for c in report.per_class
            },
            "confusion": report.confusion,
        }
    return {
        "n_train": len(tier_model.development_records()),
        "n_eval": len(cal),
        "n_eval_vendors": len(set(groups)),
        "n_high_risk": len(high),
        "cv_macro_f1": tier_model.cross_validate(tier_model.development_records()),
        "arms": out,
    }


def regression_section() -> dict[str, Any]:
    dev, cal = remediation_model.development_records(), split_of("remediation_history", CAL)
    y = np.array([r.days for r in cal], dtype=float)
    groups, x = [r.vendor_id for r in cal], [remediation_model.record_features(r) for r in cal]
    arms = {}
    for name in remediation_model.candidates():
        predicted = remediation_model.fit(name, dev).predict(x)
        mse = mean_squared_error(y, predicted)
        arms[name] = {
            "mae": mean_absolute_error(y, predicted),
            "mae_ci95": bootstrap_ci(
                groups, lambda i, p=predicted: mean_absolute_error(y[i], p[i])
            ),
            "mse": mse,
            "rmse": math.sqrt(mse),
            "r2": r2_score(y, predicted),
        }
    return {
        "n_train": len(dev),
        "n_eval": len(cal),
        "n_eval_vendors": len(set(groups)),
        "cv_mae": remediation_model.cross_validate(dev),
        "arms": arms,
    }


def text_section(paid: dict[str, Any] | None) -> dict[str, Any]:
    dev, cal = split_of("finding_texts", DEV), split_of("finding_texts", CAL)
    gold = [t.label.value for t in cal]
    dev_labels = [t.label.value for t in dev]
    arms = {
        "keyword rules": [text_classifier.keyword_rules(t.text) for t in cal],
        "TF-IDF + logistic regression": list(
            text_classifier.fit_tfidf([t.text for t in dev], dev_labels).predict(
                [t.text for t in cal]
            )
        ),
    }
    operations: dict[str, Any] = {}
    if paid:
        arms["embeddings + logistic regression"] = paid["embedding"]["predictions"]
        arms["small LLM"] = [p["label"] or "ERROR" for p in paid["llm"]["predictions"]]
        done = [p for p in paid["llm"]["predictions"] if p["label"]]
        latency = [p["latency_ms"] for p in done]
        operations = {
            "llm_model": paid["llm"]["model"],
            "llm_errors": len(cal) - len(done),
            "llm_cost_usd": sum(p["cost_usd"] for p in done),
            "llm_tokens": sum(p["tokens"] for p in done),
            "llm_p50_ms": float(np.percentile(latency, 50)) if latency else None,
            "llm_p95_ms": float(np.percentile(latency, 95)) if latency else None,
        }
    out = {}
    for name, predicted in arms.items():
        labels = [*text_classifier.LABELS, *(["ERROR"] if "ERROR" in predicted else [])]
        report = classification_report(gold, list(predicted), labels)
        out[name] = {
            "macro_f1": report.macro_f1,
            "correct": report.correct,
            "accuracy": report.accuracy,
            "accuracy_ci95": report.accuracy_ci95,
            "recall": {c.label: c.recall for c in report.per_class if c.support},
            # The costly error: calling a gap effective.
            "gaps_called_effective": report.confusion["CONTROL_GAP"]["CONTROL_EFFECTIVE"],
            "errors": [t.text_id for t, p in zip(cal, predicted, strict=True) if t.label != p],
        }
    return {"n_train": len(dev), "n_eval": len(cal), "arms": out, "operations": operations}


def run_paid(confirm: bool) -> None:
    from riskguard.observability.tracing import LangfuseTracer
    from riskguard.providers.foundry import FoundryChatModel, FoundryEmbedder
    from riskguard.providers.pricing import ModelTier, TokenUsage, default_prices
    from riskguard.providers.traced import TracedModel

    settings, prices = get_settings(), default_prices()
    dev, cal = split_of("finding_texts", DEV), split_of("finding_texts", CAL)
    texts = [t.text for t in dev + cal]
    model = FoundryChatModel.from_settings(settings, ModelTier.SMALL)
    worst = sum(
        prices.cost(
            ModelTier.SMALL, model.worst_case(text_classifier.classification_request(t.text))
        )
        for t in cal
    ) + prices.cost(ModelTier.EMBEDDING, TokenUsage(input_tokens=sum(map(len, texts))))
    print(f"{len(cal)} small-model calls and 1 embedding call; upper bound about ${worst:.3f}")
    if not confirm:
        print("Nothing sent. Add --confirm-paid to run.")
        return
    vectors = FoundryEmbedder.from_settings(settings).embed(texts, purpose="uc2.embed_texts")
    classifier = text_classifier.fit_embedding(vectors[: len(dev)], [t.label.value for t in dev])
    tracer = LangfuseTracer.from_settings(settings, base_metadata={"use_case": "uc2"})
    with tracer.trace_attributes(trace_name="uc2-classify-finding", tags=["phase-2", "eval"]):
        predictions = text_classifier.llm_predictions(
            TracedModel(model, tracer), [t.text for t in cal]
        )
    tracer.flush()
    PAID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PAID_FILE.write_text(
        json.dumps(
            {
                "texts_sha256": texts_hash(),
                "text_ids": [t.text_id for t in cal],
                "embedding": {
                    "model": settings.azure_openai_embedding_model,
                    "predictions": list(classifier.predict(np.asarray(vectors[len(dev) :]))),
                },
                "llm": {
                    "model": model.name,
                    "prompt_version": text_classifier.PROMPT_VERSION,
                    "predictions": predictions,
                },
            },
            indent=1,
        )
        + "\n"
    )


def load_paid() -> dict[str, Any] | None:
    if not PAID_FILE.exists():
        return None
    paid = json.loads(PAID_FILE.read_text())
    current = [t.text_id for t in split_of("finding_texts", CAL)]
    if paid["texts_sha256"] != texts_hash() or paid["text_ids"] != current:
        raise RuntimeError("saved paid predictions belong to different sentences")
    return paid


def _ci(pair: Sequence[float]) -> str:
    return f"{pair[0]:.2f}–{pair[1]:.2f}"


def render(result: dict[str, Any]) -> str:
    rules, tier, reg, text = (result[k] for k in ("rules", "tier", "regression", "text"))
    lines = [
        "# Phase 2 baselines",
        "",
        f"Dataset `{result['dataset']}`, policy `{result['policy']}`. Models are selected on the "
        "development split and compared on the calibration split. The locked test is untouched.",
        "",
        "**Read this first.** All data and labels are synthetic. The owner agreed with a sample of "
        "14 case tiers under policy v1; nothing else has human labels. We wrote both the formula "
        "behind the historical tiers and the policy, so they share signals such as incidents. "
        "These numbers show that the pipeline works, not that it would predict real vendors.",
        "",
        "## Rules on golden cases (development)",
        "",
        f"Of {rules['n_controls']} controls, rules decided {rules['correct'] + rules['wrong']} "
        f"({rules['wrong']} wrong) and escalated {rules['escalated']} whose facts appear only in "
        "prose. Accuracy here is expected by construction, because labels and structured facts "
        "share a source. The useful number is how much work is left for a model.",
        "",
        f"## Vendor risk tier (n = {tier['n_eval']} assessments, {tier['n_eval_vendors']} vendors)",
        "",
        "| Arm | Accuracy | Macro F1 (95% CI) | High-risk recall (95% CI) | Too low | Too high |",
        "|---|---|---|---|---|---|",
    ]
    for name, m in tier["arms"].items():
        lines.append(
            f"| {name} | {m['accuracy']:.2f} | {m['macro_f1']:.2f} ({_ci(m['macro_f1_ci95'])}) | "
            f"{m['high_risk_recall']:.2f} ({_ci(m['high_risk_recall_ci95'])}), "
            f"{m['high_risk_caught']}/{tier['n_high_risk']} | {m['too_low']} | {m['too_high']} |"
        )
    critical = tier["arms"]["heuristic"]["per_class"]["CRITICAL"]["n"]
    lines += [
        "",
        f"High risk means HIGH or CRITICAL. CRITICAL assessments evaluated: {critical}. That class "
        "is a quarter of macro F1 yet barely measured, so compare methods on accuracy, high-risk "
        "recall and the direction of errors instead.",
        "",
        f"## Remediation days (n = {reg['n_eval']} records, {reg['n_eval_vendors']} vendors)",
        "",
        "| Model | MAE (95% CI) | MSE | RMSE | R² |",
        "|---|---|---|---|---|",
    ]
    for name, m in reg["arms"].items():
        lines.append(
            f"| {name} | {m['mae']:.1f} ({m['mae_ci95'][0]:.1f}–{m['mae_ci95'][1]:.1f}) | "
            f"{m['mse']:.0f} | {m['rmse']:.1f} | {m['r2']:.2f} |"
        )
    lines += [
        "",
        f"## Finding classification from one sentence (n = {text['n_eval']})",
        "",
        "| Method | Macro F1 | Correct (95% CI) | Gap recall | Gaps called effective |",
        "|---|---|---|---|---|",
    ]
    for name, m in text["arms"].items():
        lines.append(
            f"| {name} | {m['macro_f1']:.2f} | {m['correct']}/{text['n_eval']} "
            f"({_ci(m['accuracy_ci95'])}) | {m['recall']['CONTROL_GAP']:.2f} | "
            f"{m['gaps_called_effective']} |"
        )
    ops = text["operations"]
    if ops:
        lines += [
            "",
            f"Small LLM (`{ops['llm_model']}`): {ops['llm_errors']} errors, "
            f"{ops['llm_tokens']:,} tokens, estimated ${ops['llm_cost_usd']:.4f} in total, "
            f"p50 {ops['llm_p50_ms']:.0f} ms, p95 {ops['llm_p95_ms']:.0f} ms.",
        ]
    else:
        lines += ["", "Embedding and LLM arms: **not measured yet**."]
    lines += [
        "",
        f"The ML arms learn from only {text['n_train']} sentences. The sentences, labels and "
        "keyword rules share one author, which may flatter the rules and the LLM alike.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args()
    if args.paid:
        run_paid(args.confirm_paid)
        if not args.confirm_paid:
            return 0
    result = {
        "dataset": DATASET_VERSION,
        "policy": default_policy().version,
        "rules": rules_section(),
        "tier": tier_section(),
        "regression": regression_section(),
        "text": text_section(load_paid()),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.with_suffix(".json").write_text(json.dumps(result, indent=1) + "\n")
    REPORT.with_suffix(".md").write_text(render(result))
    print(render(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
