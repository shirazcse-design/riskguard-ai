"""Estimated cost per model tier, from the versioned price file.

Prices are keyed by tier, not deployment name: `rg-large-model` is a custom name that no price
table knows. Every figure is an estimate; the Azure invoice is authoritative.
"""

from __future__ import annotations

import json
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field

from riskguard.config import REPO_ROOT
from riskguard.schemas.common import StrictModel

PRICE_FILE = REPO_ROOT / "data/policies/model_prices.json"


class ModelTier(StrEnum):
    SMALL = "small"
    LARGE = "large"
    EMBEDDING = "embedding"


class TokenUsage(StrictModel):
    input_tokens: int = Field(default=0, ge=0)  # includes cached tokens
    cached_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)  # includes reasoning tokens

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class TierPrice(StrictModel):
    input: float = Field(ge=0)
    cached_input: float = Field(ge=0)
    output: float = Field(ge=0)


class PriceTable(StrictModel):
    version: str
    currency: str
    unit: str
    status: str
    note: str
    uplift: float = Field(ge=1.0)
    tiers: dict[ModelTier, TierPrice]

    def breakdown(self, tier: ModelTier, usage: TokenUsage) -> dict[str, float]:
        price, factor = self.tiers[tier], self.uplift / 1_000_000
        cached = min(usage.cached_tokens, usage.input_tokens)
        parts = {
            "input": (usage.input_tokens - cached) * price.input * factor,
            "input_cached": cached * price.cached_input * factor,
            "output": usage.output_tokens * price.output * factor,
        }
        return {**parts, "total": sum(parts.values())}

    def cost(self, tier: ModelTier, usage: TokenUsage) -> float:
        return self.breakdown(tier, usage)["total"]


def load_prices(path: Path = PRICE_FILE) -> PriceTable:
    return PriceTable.model_validate(json.loads(path.read_text()))


@lru_cache(maxsize=1)
def default_prices() -> PriceTable:
    return load_prices()
