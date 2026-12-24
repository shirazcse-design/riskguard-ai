"""Leakage-safe 40/30/30 splits: every member of a family lands in one split."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence

from riskguard.schemas.evaluation import DatasetSplit

SALT = "rg-v1"
D, C, L = DatasetSplit.DEVELOPMENT, DatasetSplit.CALIBRATION, DatasetSplit.LOCKED_TEST


def _digest(key: str) -> str:
    return hashlib.sha256(f"{SALT}:{key}".encode()).hexdigest()


def hash_split(family_id: str) -> DatasetSplit:
    """For large datasets: a salted bucket in [0, 100)."""
    bucket = int(_digest(family_id)[:8], 16) % 100
    return D if bucket < 40 else C if bucket < 70 else L


def stratified_split(
    strata: Mapping[str, Sequence[str]], quotas: Mapping[int, tuple[int, int, int]]
) -> dict[str, DatasetSplit]:
    """For small datasets: exact quotas per stratum size, in salted-hash order."""
    out: dict[str, DatasetSplit] = {}
    for families in strata.values():
        ordered = sorted(families, key=_digest)
        labels = [
            s for s, n in zip((D, C, L), quotas[len(families)], strict=True) for _ in range(n)
        ]
        out.update(zip(ordered, labels, strict=True))
    return out


class SplitLeakageError(ValueError):
    pass


def check_no_leakage(pairs: Iterable[tuple[str, DatasetSplit]]) -> None:
    seen: dict[str, DatasetSplit] = {}
    for family, split in pairs:
        if seen.setdefault(family, split) is not split:
            raise SplitLeakageError(f"family {family} appears in two splits")
