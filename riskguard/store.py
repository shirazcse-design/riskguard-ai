"""SQLite store for cases, drafts, approvals and the audit trail.

Reads take a tenant and return nothing for another tenant's data. A state change and its audit
event share one transaction, so neither can exist without the other.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import Field

from riskguard.observability.audit import AuditEvent, AuditLog
from riskguard.schemas.common import Identifier, StrictModel, utcnow
from riskguard.schemas.review import ApprovalRecord
from riskguard.schemas.risk import CaseFile

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  tenant_id TEXT NOT NULL, case_id TEXT NOT NULL, body TEXT NOT NULL,
  PRIMARY KEY (tenant_id, case_id));
CREATE TABLE IF NOT EXISTS drafts (
  draft_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, case_id TEXT NOT NULL,
  idempotency_key TEXT NOT NULL, content_sha256 TEXT NOT NULL, body TEXT NOT NULL,
  UNIQUE (tenant_id, case_id, idempotency_key));
CREATE TABLE IF NOT EXISTS approvals (
  tenant_id TEXT NOT NULL, subject_id TEXT NOT NULL, case_id TEXT NOT NULL, body TEXT NOT NULL,
  PRIMARY KEY (tenant_id, subject_id));
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, case_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items (
  tenant_id TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL, scope_id TEXT NOT NULL,
  body TEXT NOT NULL, PRIMARY KEY (tenant_id, kind, item_id));
CREATE TABLE IF NOT EXISTS audit (sequence INTEGER PRIMARY KEY, body TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
  BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
  BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
"""


class IdempotencyConflict(ValueError):
    """The same key was reused for different content."""


class Draft(StrictModel):
    draft_id: Identifier
    tenant_id: Identifier
    case_id: Identifier
    created_by: Identifier
    idempotency_key: Identifier
    summary: str
    cited_source_ids: list[Identifier]
    proposed_tier: str  # from the scoring service, never from the model
    created_at: datetime = Field(default_factory=utcnow)


class Store:
    def __init__(self, path: Path | str = ":memory:") -> None:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
        self._lock, self._depth = threading.RLock(), 0
        self._db.executescript(_SCHEMA)
        self.audit: AuditLog = SqliteAuditLog(self)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Nested calls join the outer transaction."""
        with self._lock:
            if self._depth == 0:
                self._db.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self._db
            except BaseException:
                self._depth -= 1
                if self._depth == 0:
                    self._db.execute("ROLLBACK")
                raise
            self._depth -= 1
            if self._depth == 0:
                self._db.execute("COMMIT")

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        """Undo only this block if it fails, keeping the rest of the open transaction."""
        name = f"sp{self._depth}"
        self._db.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            self._db.execute(f"ROLLBACK TO {name}")
            raise
        finally:
            self._db.execute(f"RELEASE {name}")

    def _one(self, sql: str, *args: Any) -> str | None:
        with self._lock:
            row = self._db.execute(sql, args).fetchone()
        return row[0] if row else None

    # --- cases ---

    def add_case(self, file: CaseFile) -> None:
        with self.transaction() as db:
            db.execute(
                "INSERT INTO cases VALUES (?, ?, ?)",
                (file.case.tenant_id, file.case.case_id, file.model_dump_json()),
            )

    def get_case(self, tenant_id: str, case_id: str) -> CaseFile | None:
        body = self._one(
            "SELECT body FROM cases WHERE tenant_id = ? AND case_id = ?", tenant_id, case_id
        )
        return CaseFile.model_validate_json(body) if body else None

    def list_cases(self, tenant_id: str) -> list[CaseFile]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM cases WHERE tenant_id = ? ORDER BY case_id", (tenant_id,)
            ).fetchall()
        return [CaseFile.model_validate_json(row[0]) for row in rows]

    # --- drafts ---

    def create_draft(self, draft: Draft) -> tuple[Draft, bool]:
        """Return (draft, created). Repeating the same request returns the original draft."""
        content = json.dumps([draft.summary, sorted(draft.cited_source_ids)])
        digest = hashlib.sha256(content.encode()).hexdigest()
        with self.transaction() as db:
            row = db.execute(
                "SELECT content_sha256, body FROM drafts"
                " WHERE tenant_id = ? AND case_id = ? AND idempotency_key = ?",
                (draft.tenant_id, draft.case_id, draft.idempotency_key),
            ).fetchone()
            if row:
                if row[0] != digest:
                    raise IdempotencyConflict("idempotency key already used for another draft")
                return Draft.model_validate_json(row[1]), False
            db.execute(
                "INSERT INTO drafts VALUES (?, ?, ?, ?, ?, ?)",
                (draft.draft_id, draft.tenant_id, draft.case_id, draft.idempotency_key, digest,
                 draft.model_dump_json()),
            )  # fmt: skip
        return draft, True

    def get_draft(self, tenant_id: str, case_id: str, draft_id: str) -> Draft | None:
        body = self._one(
            "SELECT body FROM drafts WHERE tenant_id = ? AND case_id = ? AND draft_id = ?",
            tenant_id, case_id, draft_id,
        )  # fmt: skip
        return Draft.model_validate_json(body) if body else None

    # --- agent runs ---

    def save_run(self, tenant_id: str, case_id: str, run_id: str, body: str) -> None:
        with self.transaction() as db:
            db.execute("INSERT INTO runs VALUES (?, ?, ?, ?)", (run_id, tenant_id, case_id, body))

    def list_runs(self, tenant_id: str, case_id: str | None = None) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM runs WHERE tenant_id = ? AND (? IS NULL OR case_id = ?)"
                " ORDER BY rowid DESC",
                (tenant_id, case_id, case_id),
            ).fetchall()
        return [row[0] for row in rows]

    # --- other use-case records: plans, acceptances, questionnaires, alerts, agents ---

    def save_item(self, tenant_id: str, kind: str, item_id: str, scope_id: str, body: str) -> None:
        with self.transaction() as db:
            db.execute(
                "INSERT OR REPLACE INTO items VALUES (?, ?, ?, ?, ?)",
                (tenant_id, kind, item_id, scope_id, body),
            )

    def get_item(self, tenant_id: str, kind: str, item_id: str) -> str | None:
        return self._one(
            "SELECT body FROM items WHERE tenant_id = ? AND kind = ? AND item_id = ?",
            tenant_id, kind, item_id,
        )  # fmt: skip

    def list_items(self, tenant_id: str, kind: str, scope_id: str | None = None) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM items WHERE tenant_id = ? AND kind = ?"
                " AND (? IS NULL OR scope_id = ?) ORDER BY rowid",
                (tenant_id, kind, scope_id, scope_id),
            ).fetchall()
        return [row[0] for row in rows]

    def scope_ids(self, tenant_id: str) -> frozenset[str]:
        """Everything a tenant's reviewers may open: its cases and its other records."""
        with self._lock:
            rows = self._db.execute(
                "SELECT case_id FROM cases WHERE tenant_id = ?"
                " UNION SELECT scope_id FROM items WHERE tenant_id = ?",
                (tenant_id, tenant_id),
            ).fetchall()
        return frozenset(row[0] for row in rows)

    # --- approvals ---

    def get_approval(self, tenant_id: str, subject_id: str) -> ApprovalRecord | None:
        body = self._one(
            "SELECT body FROM approvals WHERE tenant_id = ? AND subject_id = ?",
            tenant_id, subject_id,
        )  # fmt: skip
        return ApprovalRecord.model_validate_json(body) if body else None

    def list_approvals(self, tenant_id: str, case_id: str | None = None) -> list[ApprovalRecord]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM approvals WHERE tenant_id = ? AND (? IS NULL OR case_id = ?)"
                " ORDER BY subject_id",
                (tenant_id, case_id, case_id),
            ).fetchall()
        return [ApprovalRecord.model_validate_json(row[0]) for row in rows]

    def save_approval(self, record: ApprovalRecord, *, expected: ApprovalRecord | None) -> None:
        """Write only if the stored record is still `expected`, so decisions cannot race."""
        with self.transaction() as db:
            if self.get_approval(record.tenant_id, record.subject_id) != expected:
                raise RuntimeError("the approval changed since it was read")
            db.execute(
                "INSERT OR REPLACE INTO approvals VALUES (?, ?, ?, ?)",
                (record.tenant_id, record.subject_id, record.case_id, record.model_dump_json()),
            )


class SqliteAuditLog(AuditLog):
    def __init__(self, store: Store) -> None:
        super().__init__()
        self._backing = store

    def append(self, **fields: Any) -> AuditEvent:
        with self._backing.transaction():  # reading the last hash and appending are one step
            return super().append(**fields)

    def _last(self) -> AuditEvent | None:
        body = self._backing._one("SELECT body FROM audit ORDER BY sequence DESC LIMIT 1")
        return AuditEvent.model_validate_json(body) if body else None

    def _store(self, event: AuditEvent) -> None:
        with self._backing.transaction() as db:
            db.execute("INSERT INTO audit VALUES (?, ?)", (event.sequence, event.model_dump_json()))

    @property
    def events(self) -> tuple[AuditEvent, ...]:
        with self._backing._lock:
            rows = self._backing._db.execute("SELECT body FROM audit ORDER BY sequence").fetchall()
        return tuple(AuditEvent.model_validate_json(row[0]) for row in rows)


def seed_demo(store: Store) -> Store:
    """Load the open synthetic records, without labels, and the decoy tenant's case."""
    from riskguard.datagen.build import load, load_cases
    from riskguard.schemas.evaluation import DatasetSplit

    for file in [*(b.case_file() for b in load_cases()), *load("decoy_cases")]:
        if store.get_case(file.case.tenant_id, file.case.case_id) is None:
            store.add_case(file)
    for x in load("agent_manifests"):
        m = x.manifest
        store.save_item(m.tenant_id, "manifest", m.agent_id, m.agent_id, m.model_dump_json())
    for x in load("questionnaires"):
        q = x.questionnaire
        if x.split is not DatasetSplit.LOCKED_TEST:
            ident = q.questionnaire_id
            store.save_item(q.tenant_id, "questionnaire", ident, ident, q.model_dump_json())
    return store
