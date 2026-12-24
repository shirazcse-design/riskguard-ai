"""Persisted hard cap on paid inference.

Before each request the caller reserves its worst-case cost; the reservation is refused if spend
plus open reservations would pass the cap. Afterwards it is settled to the actual cost. A
request whose outcome is unknown (timeout, crash) keeps its full reservation, so uncertainty
always counts against the budget. SQLite's write lock makes this safe across processes.
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from riskguard.config import APPROVED_SPEND_CAP_USD, Settings
from riskguard.schemas.common import utcnow


class SpendCapExceeded(RuntimeError):
    pass


class SpendLedger:
    def __init__(self, path: Path, cap_usd: float = APPROVED_SPEND_CAP_USD) -> None:
        if not 0 < cap_usd <= APPROVED_SPEND_CAP_USD:
            raise ValueError(f"cap must be in (0, {APPROVED_SPEND_CAP_USD}]")
        self.path, self.cap_usd = path, cap_usd
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS spend (id TEXT PRIMARY KEY, created_at TEXT NOT NULL,"
                " purpose TEXT NOT NULL, tier TEXT NOT NULL, status TEXT NOT NULL,"
                " usd REAL NOT NULL, input_tokens INTEGER, output_tokens INTEGER)"
            )

    @classmethod
    def from_settings(cls, settings: Settings) -> SpendLedger:
        return cls(settings.spend_ledger_path, settings.spend_cap_usd)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    @staticmethod
    def _committed(db: sqlite3.Connection) -> float:
        return float(db.execute("SELECT COALESCE(SUM(usd), 0) FROM spend").fetchone()[0])

    def reserve(self, worst_case_usd: float, *, purpose: str, tier: str) -> str:
        if not math.isfinite(worst_case_usd) or worst_case_usd < 0:
            raise ValueError("worst-case cost must be a finite, non-negative number")
        with self._transaction() as db:
            committed = self._committed(db)
            if committed + worst_case_usd > self.cap_usd:
                raise SpendCapExceeded(
                    f"request could cost up to ${worst_case_usd:.4f}; "
                    f"${committed:.4f} of ${self.cap_usd:.2f} is already committed"
                )
            reservation = uuid4().hex
            db.execute(
                "INSERT INTO spend VALUES (?, ?, ?, ?, 'RESERVED', ?, NULL, NULL)",
                (reservation, utcnow().isoformat(), purpose, tier, worst_case_usd),
            )
        return reservation

    def _close(self, reservation: str, status: str, usd: float, tokens: tuple[int, int]) -> None:
        with self._transaction() as db:
            changed = db.execute(
                "UPDATE spend SET status = ?, usd = ?, input_tokens = ?, output_tokens = ?"
                " WHERE id = ? AND status = 'RESERVED'",
                (status, usd, *tokens, reservation),
            ).rowcount
            if changed != 1:
                raise ValueError("reservation is unknown or already closed")

    def settle(
        self, reservation: str, usd: float, *, input_tokens: int, output_tokens: int
    ) -> None:
        self._close(reservation, "SETTLED", usd, (input_tokens, output_tokens))

    def release(self, reservation: str) -> None:
        """Only for requests the service definitely rejected without billing."""
        self._close(reservation, "RELEASED", 0.0, (0, 0))

    @property
    def committed_usd(self) -> float:
        with self._transaction() as db:
            return self._committed(db)

    @property
    def remaining_usd(self) -> float:
        return max(0.0, self.cap_usd - self.committed_usd)
