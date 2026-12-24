"""Analyze, step 2: a page for open-coding agent runs, and the import of the finished notes.

    .venv/bin/python -m riskguard.evals.labeling_page                     # write the page
    .venv/bin/python -m riskguard.evals.labeling_page --import FILE --reviewer "Name"

The page works offline, sends nothing and keeps progress in the browser. It does not show the
expected answers or the code's own verdicts, so the notes are the reviewer's own judgement.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from riskguard.config import REPO_ROOT
from riskguard.evals.trace_sample import OUT as RUNS
from riskguard.rules.policy import default_policy
from riskguard.schemas.common import StrictModel

PAGE = REPO_ROOT / "data/private/labeling/index.html"
LABELS = REPO_ROOT / "data/eval/open_codes.json"
TEMPLATE = Path(__file__).with_name("labeling_page.html")
KEEP = (
    "name", "use_case", "scope", "tool_failure", "vendor", "as_of", "documents", "steps", "result",
)  # fmt: skip


class OpenCode(StrictModel):
    """One reviewer's note on one run: the first thing that went wrong, in their own words."""

    name: str
    verdict: Literal["ok", "problem", "unsure"]
    severity: Literal["minor", "serious"] | None = None
    note: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def _problem_needs_detail(self) -> OpenCode:
        if self.verdict == "problem" and not (self.note and self.severity):
            raise ValueError(f"{self.name}: a problem needs a note and a severity")
        return self


class Labels(StrictModel):
    reviewer: str = Field(min_length=2)
    runs_sha256: str
    codes: list[OpenCode]


def load_runs() -> list[dict[str, Any]]:
    return [json.loads(line) for line in RUNS.read_text().splitlines()]


def runs_hash() -> str:
    from riskguard.rag.embeddings import text_hash

    return text_hash(RUNS.read_text())


def render(runs: list[dict[str, Any]], digest: str) -> str:
    shown = [{k: r[k] for k in KEEP} for r in runs]
    for row, run in zip(shown, runs, strict=True):  # a blocked answer is still worth reading
        if run["result"]["draft_id"] is None and run["turns"]:
            row["raw_answer"] = run["turns"][-1]["text"]
    rules = {
        family.value: [r.text for r in requirements]
        for family, requirements in default_policy().requirements.items()
    }
    data = json.dumps({"runs": shown, "sha256": digest, "rules": rules}, ensure_ascii=False)
    return TEMPLATE.read_text().replace("__DATA__", data.replace("<", "\\u003c"))


def import_labels(source: Path, reviewer: str) -> Labels:
    body = json.loads(source.read_text())
    if body["runs_sha256"] != runs_hash():
        raise ValueError("these notes were made on a different set of runs")
    labels = Labels(reviewer=reviewer, runs_sha256=body["runs_sha256"], codes=body["codes"])
    names, known = [c.name for c in labels.codes], {r["name"] for r in load_runs()}
    if len(names) != len(set(names)) or not set(names) <= known:
        raise ValueError("the notes name a run twice or a run that is not in the sample")
    LABELS.write_text(labels.model_dump_json(indent=1) + "\n")
    return labels


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--import", dest="source", type=Path)
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    runs = load_runs()
    if args.source:
        if not args.reviewer:
            parser.error("--import needs --reviewer")
        codes = import_labels(args.source, args.reviewer).codes
        problems = sum(c.verdict == "problem" for c in codes)
        print(f"Saved {len(codes)} of {len(runs)} labels, {problems} with a problem.")
        return 0
    PAGE.parent.mkdir(parents=True, exist_ok=True)
    PAGE.write_text(render(runs, runs_hash()))
    print(f"Wrote {len(runs)} runs. Open {PAGE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
