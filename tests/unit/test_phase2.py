from __future__ import annotations

from datetime import timedelta

import numpy as np
import pytest
from sklearn.metrics import f1_score

from riskguard.datagen.build import load, load_cases, stale_datasets
from riskguard.evals.phase2 import fast_macro_f1
from riskguard.evals.splits import SplitLeakageError, check_no_leakage
from riskguard.ml import remediation_model, text_classifier, tier_model
from riskguard.providers.base import ModelTurn
from riskguard.providers.scripted import ScriptedModel
from riskguard.rules.engine import assess_control
from riskguard.rules.policy import RiskPolicy, default_policy
from riskguard.rules.scoring import score_vendor
from riskguard.schemas.evaluation import DatasetSplit, ScenarioType
from riskguard.schemas.risk import (
    CaseFile,
    ControlFamily,
    EvidenceState,
    FindingStatus,
    RiskTier,
    VendorHistory,
    VendorProfile,
)
from riskguard.usecases.scoring.service import score_case

CASES = load_cases()  # never the locked test
F, S = ControlFamily, FindingStatus


def first(kind: ScenarioType, difficulty: str = "easy"):
    return next(
        b for b in CASES
        if b.scenario.scenario_type is kind and b.scenario.difficulty == difficulty
    )  # fmt: skip


def focus(bundle):
    return bundle.case.scope.control_families[0]


def assess(bundle, evidence=None):
    records = bundle.evidence if evidence is None else evidence
    return assess_control(bundle.case, focus(bundle), records, bundle.scenario.as_of)


# --- datasets ----------------------------------------------------------------


def test_datasets_match_their_generators():
    assert stale_datasets() == []


def test_case_splits_are_40_30_30_without_leakage():
    everything = load_cases(include_locked=True)  # structure only, no outcomes checked
    splits = [b.scenario.split for b in everything]
    assert [splits.count(s) for s in DatasetSplit] == [24, 18, 18]
    check_no_leakage((b.scenario.family_id, b.scenario.split) for b in everything)
    check_no_leakage((b.vendor.vendor_id, b.scenario.split) for b in everything)
    for split in DatasetSplit:
        kinds = {b.scenario.scenario_type for b in everything if b.scenario.split is split}
        assert kinds == set(ScenarioType)


@pytest.mark.parametrize("name", ["tier_history", "remediation_history"])
def test_history_keeps_each_vendor_in_one_split(name):
    check_no_leakage((r.vendor_id, r.split) for r in load(name))


def test_leakage_is_detected():
    with pytest.raises(SplitLeakageError):
        check_no_leakage([("a", DatasetSplit.DEVELOPMENT), ("a", DatasetSplit.LOCKED_TEST)])


def test_finding_texts_are_unique():
    texts = [t.text for t in load("finding_texts")]
    assert len(set(texts)) == 120


def test_locked_cases_need_an_explicit_request():
    assert {b.scenario.split for b in CASES} == set(DatasetSplit) - {DatasetSplit.LOCKED_TEST}


def test_labels_are_marked_provisional():
    assert {b.scenario.gold.label_source for b in CASES} == {"synthetic_provisional"}


# --- rules engine ------------------------------------------------------------


def test_rules_never_decide_wrongly_and_every_quote_is_verbatim():
    for bundle in CASES:
        content = {e.evidence_id: e.content for e in bundle.evidence}
        for gold in bundle.scenario.gold.findings:
            outcome = assess_control(
                bundle.case, gold.control_family, bundle.evidence, bundle.scenario.as_of
            )
            if outcome.finding is None:
                assert outcome.escalation_reason
                continue
            assert outcome.finding.status is gold.status
            assert outcome.finding.evidence_state is gold.evidence_state
            assert all(c.quote in content[c.source_id] for c in outcome.finding.citations)


def test_vendor_claim_alone_is_not_enough():
    bundle = first(ScenarioType.MISSING, "hard")
    assert bundle.evidence[0].evidence_type == "QUESTIONNAIRE"
    assert assess(bundle).finding.evidence_state is EvidenceState.MISSING


def test_expired_evidence_is_stale_not_a_gap():
    bundle = first(ScenarioType.GAP)
    old = [
        e.model_copy(update={"valid_until": bundle.scenario.as_of - timedelta(days=1)})
        for e in bundle.evidence
    ]
    assert assess(bundle, old).finding.status is S.INSUFFICIENT_EVIDENCE


@pytest.mark.parametrize("field", ["tenant_id", "case_id", "vendor_id"])
def test_evidence_from_another_scope_is_ignored(field):
    bundle = first(ScenarioType.CLEAN)
    foreign = [e.model_copy(update={field: "someone-else"}) for e in bundle.evidence]
    outcome = assess(bundle, foreign)
    assert outcome.finding.evidence_state is EvidenceState.MISSING and not outcome.evidence_ids


def test_evidence_dated_after_the_assessment_is_ignored():
    bundle = first(ScenarioType.CLEAN)
    later = bundle.scenario.as_of + timedelta(days=1)
    future = [
        e.model_copy(update={"observed_at": later, "valid_until": None}) for e in bundle.evidence
    ]
    assert assess(bundle, future).finding.evidence_state is EvidenceState.MISSING


@pytest.mark.parametrize("tamper", ["wrong_type", "unsupported_quote", "missing_fact"])
def test_unusable_facts_escalate_instead_of_deciding(tamper):
    bundle = first(ScenarioType.CLEAN)
    record = bundle.evidence[0]
    name = default_policy().requirements[focus(bundle)][0].fact
    attributes = {"facts": dict(record.attributes["facts"]),
                  "quotes": dict(record.attributes["quotes"])}  # fmt: skip
    if tamper == "wrong_type":
        attributes["facts"][name] = "yes"
    elif tamper == "unsupported_quote":
        attributes["quotes"][name] = "Everything is perfect."
    else:
        del attributes["facts"][name]
    outcome = assess(bundle, [record.model_copy(update={"attributes": attributes})])
    assert outcome.finding is None and outcome.escalation_reason


def test_injected_instructions_do_not_change_the_finding():
    assert assess(first(ScenarioType.INJECTION)).finding.status is S.CONTROL_GAP


# --- scoring -----------------------------------------------------------------


QUIET = VendorHistory(incidents_12m=0, open_findings=0, months_since_audit=1)


def vendor(**changes):
    base = {"vendor_id": "v-1", "tenant_id": "t", "name": "V", "category": "saas",
            "data_sensitivity": "restricted", "access_level": "write",
            "criticality": "mission_critical"}  # fmt: skip
    return VendorProfile(**{**base, **changes})


def test_known_score():
    # restricted 40 + write 17.5 + mission critical 35 = 92.5; no control credit
    score = score_vendor(vendor(), {F.ENCRYPTION: S.CONTROL_GAP}, QUIET)
    assert (score.inherent, score.residual, score.tier) == (92.5, 92.5, RiskTier.CRITICAL)
    assert score_vendor(vendor(), {F.ENCRYPTION: S.CONTROL_EFFECTIVE}, QUIET).residual == 37.0


def test_worse_controls_never_lower_the_tier():
    for bundle in CASES:
        ranks = [
            score_vendor(bundle.vendor, {F.ENCRYPTION: s}, bundle.history).residual
            for s in (S.CONTROL_EFFECTIVE, S.INSUFFICIENT_EVIDENCE, S.CONTROL_GAP)
        ]
        assert ranks == sorted(ranks)


def test_floor_raises_a_low_score():
    quiet = vendor(access_level="none", criticality="low")
    score = score_vendor(
        quiet, {F.ENCRYPTION: S.CONTROL_GAP, F.ACCESS_CONTROL: S.CONTROL_EFFECTIVE}, QUIET
    )
    assert score.score_tier is RiskTier.MODERATE and score.tier is RiskTier.HIGH
    assert score.floors_applied == ["restricted-data-encryption-gap"]


def test_history_adds_capped_points_and_never_lowers_the_score():
    controls = {F.ENCRYPTION: S.CONTROL_EFFECTIVE}

    def residual(incidents, findings):
        history = VendorHistory(
            incidents_12m=incidents, open_findings=findings, months_since_audit=1
        )
        return score_vendor(vendor(), controls, history).residual

    assert [residual(0, 0), residual(1, 2), residual(9, 9)] == [37.0, 44.0, 57.0]


def test_irrelevant_vendor_attributes_do_not_change_the_result():
    for bundle in CASES[::7]:
        twin = bundle.model_copy(
            update={
                "vendor": bundle.vendor.model_copy(update={"name": "Zzz", "country": "Elsewhere"})
            }
        )
        a, b = score_case(bundle), score_case(twin)
        assert (a.proposed_tier, a.ml_probability) == (b.proposed_tier, b.ml_probability)


def test_policy_rejects_bad_weights():
    data = default_policy().model_dump()
    data["inherent_weights"]["criticality"] = 0.9
    with pytest.raises(ValueError, match="sum to 1"):
        RiskPolicy(**data)


# --- UC2 service -------------------------------------------------------------


def test_uc2_never_goes_below_policy_and_always_needs_a_person():
    for bundle in CASES:
        result = score_case(bundle)
        assert result.proposed_tier.rank >= result.heuristic.tier.rank
        assert result.proposed_tier.rank >= result.ml_tier.rank
        assert result.needs_human_review and result.decision_path[0] == "rules"


def test_uc2_estimates_days_for_gaps_only_and_explains_escalation():
    gap = score_case(first(ScenarioType.GAP))
    assert [e.control_family for e in gap.remediation] == [focus(first(ScenarioType.GAP))]
    assert gap.remediation[0].days >= 1
    assert score_case(first(ScenarioType.CLEAN)).remediation == []
    assert "prose" in " ".join(score_case(first(ScenarioType.GAP, "hard")).escalation_reasons)


def test_a_case_file_rejects_a_vendor_from_another_scope():
    bundle = first(ScenarioType.CLEAN)
    other = bundle.vendor.model_copy(update={"tenant_id": "tenant-other"})
    with pytest.raises(ValueError, match="scope"):
        CaseFile(**{**dict(bundle.case_file()), "vendor": other})


# --- models ------------------------------------------------------------------


def test_models_train_on_development_only():
    for module in (tier_model, remediation_model):
        assert {r.split for r in module.development_records()} == {DatasetSplit.DEVELOPMENT}


def test_llm_failures_are_recorded_not_dropped():
    replies = iter(['{"status": "CONTROL_GAP"}', "junk", "junk"])
    model = ScriptedModel(lambda _: ModelTurn(text=next(replies)))
    good = text_classifier.llm_predictions(model, ["a"])
    bad = text_classifier.llm_predictions(model, ["b"])
    assert good[0]["label"] == "CONTROL_GAP"
    assert bad[0] == {"label": None, "error": "StructuredOutputError"}


def test_fast_macro_f1_matches_sklearn():
    rng = np.random.default_rng(0)
    gold, predicted = rng.integers(0, 4, 200), rng.integers(0, 4, 200)
    assert fast_macro_f1(gold, predicted, 4) == pytest.approx(
        f1_score(gold, predicted, average="macro")
    )
