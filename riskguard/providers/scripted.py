"""Offline models. Their output is never agent performance and is always labelled as such."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from riskguard.providers.base import ModelRequest, ModelTurn
from riskguard.providers.pricing import ModelTier


class ScriptedModel:
    """Deterministic policy for tests and harness checks."""

    def __init__(
        self,
        policy: Callable[[ModelRequest], ModelTurn],
        *,
        name: str = "scripted",
        tier: ModelTier = ModelTier.SMALL,
    ) -> None:
        self.name, self.tier, self._policy = name, tier, policy

    def complete(self, request: ModelRequest) -> ModelTurn:
        return self._policy(request)


class ReplayExhausted(RuntimeError):
    pass


class ReplayModel:
    """Plays back the recorded turns of a real run, for the zero-cost demo mode."""

    def __init__(
        self, turns: Iterable[ModelTurn], *, source: str, tier: ModelTier = ModelTier.SMALL
    ) -> None:
        self.name, self.tier = f"replay:{source}", tier
        self._turns = iter(list(turns))

    def complete(self, request: ModelRequest) -> ModelTurn:
        turn = next(self._turns, None)
        if turn is None:
            raise ReplayExhausted("the recording has no more turns")
        return turn.model_copy(update={"cost_usd": 0.0})  # nothing is billed on replay
