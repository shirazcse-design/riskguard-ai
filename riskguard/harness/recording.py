"""Record a real run's model turns, and replay them at no cost for the demo.

A replay runs the real tools, checks and approval steps again; only the model is played back.
Replays are always labelled and are never sent to Langfuse as live runs.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from riskguard.config import REPO_ROOT
from riskguard.providers.base import ChatModel, ModelRequest, ModelTurn
from riskguard.providers.scripted import ReplayModel

RECORDINGS = REPO_ROOT / "data/recorded_runs"


class RecordingModel:
    def __init__(self, inner: ChatModel) -> None:
        self._inner, self.turns = inner, []
        self.name, self.tier = inner.name, inner.tier

    def complete(self, request: ModelRequest) -> ModelTurn:
        turn = self._inner.complete(request)
        # Provider items hold encrypted reasoning that a replay does not need.
        self.turns.append(turn.model_copy(update={"output_items": []}))
        return turn

    def save(self, use_case: str, case_id: str, *, agent: str, version: str) -> None:
        RECORDINGS.mkdir(parents=True, exist_ok=True)
        body = {
            "agent": agent,
            "agent_version": version,
            "model": self.name,
            "recorded_on": datetime.now().astimezone().date().isoformat(),
            "turns": [t.model_dump(mode="json") for t in self.turns],
        }
        path = RECORDINGS / f"{use_case}-{case_id}.json"
        path.write_text(json.dumps(body, indent=1) + "\n")


def load_recording(use_case: str, case_id: str) -> tuple[ReplayModel, dict[str, Any]] | None:
    path = RECORDINGS / f"{use_case}-{case_id}.json"
    if path.parent != RECORDINGS or not path.exists():
        return None
    body = json.loads(path.read_text())
    turns = [ModelTurn.model_validate(t) for t in body.pop("turns")]
    return ReplayModel(turns, source=f"{body['model']} {body['recorded_on']}"), body


def recorded_cases(use_case: str) -> set[str]:
    return {p.stem.removeprefix(f"{use_case}-") for p in RECORDINGS.glob(f"{use_case}-*.json")}


def recorded_queries() -> list[str]:
    """Policy searches in saved runs. Their embeddings are cached so a replay retrieves the same."""
    queries = []
    for path in sorted(RECORDINGS.glob("*.json")):
        for turn in json.loads(path.read_text())["turns"]:
            for call in turn["tool_calls"]:
                if call["name"] == "search_risk_policy":
                    queries.append(json.loads(call["arguments"])["query"])
    return queries
