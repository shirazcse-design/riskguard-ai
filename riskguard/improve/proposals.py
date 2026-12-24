"""Improvement proposals: automation may propose, only a named person may decide.

    .venv/bin/python -m riskguard.improve.proposals                                   # list
    .venv/bin/python -m riskguard.improve.proposals ID approve --by "NAME" --note "WHY"
    .venv/bin/python -m riskguard.improve.proposals ID activate --by "NAME"
    .venv/bin/python -m riskguard.improve.proposals ID roll-back --by "NAME" --note "WHY"

A proposal can change only `data/agents/active.json`, which says what the app runs. It cannot
change permissions, gates, data or the locked test. Activation leaves the app refusing live runs
until the new version is published to Foundry. The command trusts the name it is given: it is a
record of who decided, not proof of identity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from riskguard.config import REPO_ROOT
from riskguard.schemas.common import Identifier, StrictModel, utcnow

ROOT = REPO_ROOT / "data/improvements"
ACTIVE = REPO_ROOT / "data/agents/active.json"
AUTOMATION = frozenset({"claude", "claude-code", "automation", "riskguard"})
GENESIS = "0" * 64

State = Literal["PROPOSED", "APPROVED", "REJECTED", "ACTIVE", "ROLLED_BACK"]
Action = Literal["propose", "approve", "reject", "activate", "roll-back"]
STEPS: dict[str, tuple[State, State]] = {
    "approve": ("PROPOSED", "APPROVED"),
    "reject": ("PROPOSED", "REJECTED"),
    "activate": ("APPROVED", "ACTIVE"),
    "roll-back": ("ACTIVE", "ROLLED_BACK"),
}


class ActiveVersions(StrictModel):
    uc1_design: Identifier  # a key of `UC1_DESIGNS` in riskguard/agents/specs.py


class Proposal(StrictModel):
    proposal_id: Identifier
    title: str
    problem: str
    change: ActiveVersions
    previous: ActiveVersions
    evidence: dict[str, Any]  # sandbox results the decision rests on
    criteria: dict[str, dict[str, bool]]  # split -> criterion -> met
    risks: list[str]
    proposed_by: str
    state: State = "PROPOSED"


class Event(StrictModel):
    sequence: int = Field(ge=0)
    proposal_id: Identifier
    action: Action
    actor: str
    note: str
    at: str
    proposal_sha256: str
    previous_hash: str
    hash: str = ""


class ProposalError(RuntimeError):
    pass


def _digest(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


class Proposals:
    def __init__(self, root: Path = ROOT, active: Path = ACTIVE) -> None:
        self.root, self.active_path, self.log = root, active, root / "decisions.jsonl"

    def active(self) -> ActiveVersions:
        return ActiveVersions.model_validate_json(self.active_path.read_text())

    def get(self, proposal_id: str) -> Proposal:
        return Proposal.model_validate_json((self.root / f"{proposal_id}.json").read_text())

    def all(self) -> list[Proposal]:
        return [self.get(p.stem) for p in sorted(self.root.glob("*.json"))]

    def events(self) -> list[Event]:
        """The decision log. Raises if a line was changed, removed or reordered."""
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        events, previous = [Event.model_validate_json(line) for line in lines], GENESIS
        for n, e in enumerate(events):
            if (e.sequence, e.previous_hash) != (n, previous) or e.hash != _digest(
                e.model_dump(exclude={"hash"})
            ):
                raise ProposalError(f"the decision log was changed at line {n + 1}")
            previous = e.hash
        return events

    def _record(self, p: Proposal, action: Action, actor: str, note: str) -> None:
        events = self.events()
        event = Event(
            sequence=len(events), proposal_id=p.proposal_id, action=action, actor=actor,
            note=note, at=utcnow().isoformat(timespec="seconds"),
            proposal_sha256=_digest(p.model_dump(mode="json", exclude={"state"})),
            previous_hash=events[-1].hash if events else GENESIS,
        )  # fmt: skip
        event.hash = _digest(event.model_dump(exclude={"hash"}))
        self.root.mkdir(parents=True, exist_ok=True)
        with self.log.open("a") as out:
            out.write(event.model_dump_json() + "\n")
        (self.root / f"{p.proposal_id}.json").write_text(p.model_dump_json(indent=1) + "\n")

    def propose(self, p: Proposal) -> None:
        if (self.root / f"{p.proposal_id}.json").exists():
            raise ProposalError(f"{p.proposal_id} already exists")
        if p.state != "PROPOSED" or p.previous != self.active():
            raise ProposalError("a proposal must start from what is active now")
        self._record(p, "propose", p.proposed_by, p.title)

    def decide(self, proposal_id: str, action: Action, actor: str, note: str = "") -> Proposal:
        p, actor = self.get(proposal_id), actor.strip()
        if action not in STEPS or p.state != STEPS[action][0]:
            raise ProposalError(f"cannot {action} a proposal that is {p.state.lower()}")
        if len(actor) < 2 or actor.lower() in AUTOMATION | {p.proposed_by.lower()}:
            raise ProposalError("a named person who did not write the proposal must decide")
        if action != "activate" and not note.strip():
            raise ProposalError(f"{action} needs a note")
        proposed = next(
            (e for e in self.events() if e.proposal_id == proposal_id and e.action == "propose"),
            None,
        )
        content = _digest(p.model_dump(mode="json", exclude={"state"}))
        if proposed is None or proposed.proposal_sha256 != content:
            raise ProposalError("the proposal was edited after it was submitted")
        if action in ("activate", "roll-back"):
            before, after = p.previous, p.change
            if action == "roll-back":
                before, after = after, before
            if self.active() != before:
                raise ProposalError("the active version changed since this proposal")
            self.active_path.write_text(after.model_dump_json(indent=1) + "\n")
        p.state = STEPS[action][1]
        self._record(p, action, actor, note.strip())
        return p


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("proposal_id", nargs="?")
    parser.add_argument("action", nargs="?", choices=list(STEPS))
    parser.add_argument("--by", default="")
    parser.add_argument("--note", default="")
    args = parser.parse_args()
    proposals = Proposals()
    if args.proposal_id and args.action:
        try:
            p = proposals.decide(args.proposal_id, args.action, args.by, args.note)
        except ProposalError as exc:
            raise SystemExit(f"Refused: {exc}.") from None
        print(f"{p.proposal_id} is now {p.state}.")
        if args.action in ("activate", "roll-back"):
            print("Next: .venv/bin/python -m riskguard.agents.foundry --publish")
        return 0
    for p in proposals.all():
        print(f"{p.proposal_id}: {p.state}. {p.title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
