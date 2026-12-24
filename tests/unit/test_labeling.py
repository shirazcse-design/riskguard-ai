"""Open-coding: the sample stays on development data and the page stays blind and safe."""

import json

import pytest

from riskguard.datagen.build import load_cases
from riskguard.evals import labeling_page, trace_sample
from riskguard.schemas.evaluation import DatasetSplit

RUN = {
    "name": "uc1-x", "use_case": "uc1", "scope": "x", "tool_failure": [], "vendor": None,
    "as_of": None, "documents": [{"content": "</script><script>alert(1)</script>"}], "steps": [],
    "turns": [{"text": "blocked answer"}], "result": {"draft_id": None},
}  # fmt: skip


def test_the_sample_uses_development_cases_only():
    split = {b.case.case_id: b.scenario.split for b in load_cases()}
    sample = trace_sample.plan_sample()
    assert len(sample) == len({trace_sample.run_name(*s) for s in sample})
    assert 20 <= len(sample) <= 30
    for use_case, scope, _ in sample:
        if use_case != "uc6":
            assert split[scope] is DatasetSplit.DEVELOPMENT
        else:
            assert scope in ("qst-01", "qst-02")


def test_document_text_cannot_break_out_of_the_page():
    page = labeling_page.render([RUN], "0" * 64)
    assert "<script>alert(1)" not in page
    assert "innerHTML" not in page and "blocked answer" in page
    assert "http://" not in page and "https://" not in page


@pytest.fixture
def sample(tmp_path, monkeypatch):
    runs = tmp_path / "runs.jsonl"
    runs.write_text(json.dumps(RUN) + "\n")
    monkeypatch.setattr(labeling_page, "RUNS", runs)
    monkeypatch.setattr(labeling_page, "LABELS", tmp_path / "labels.json")

    def write(digest=None, **code):
        path = tmp_path / "notes.json"
        body = {"runs_sha256": digest or labeling_page.runs_hash(),
                "codes": [{"name": "uc1-x", "verdict": "ok", **code}]}  # fmt: skip
        path.write_text(json.dumps(body))
        return path

    return write


def test_notes_are_imported_with_a_named_reviewer(sample):
    labels = labeling_page.import_labels(
        sample(verdict="problem", severity="minor", note="Wrong tier."), "Reviewer"
    )
    assert labels.codes[0].note == "Wrong tier."
    assert json.loads(labeling_page.LABELS.read_text())["reviewer"] == "Reviewer"


@pytest.mark.parametrize(
    "bad", [{"digest": "0" * 64}, {"name": "other"}, {"verdict": "problem"}, {"verdict": "great"}]
)
def test_bad_notes_are_refused(sample, bad):
    with pytest.raises(ValueError):
        labeling_page.import_labels(sample(**bad), "Reviewer")
    assert not labeling_page.LABELS.exists()
