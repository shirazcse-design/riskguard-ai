"""UC3: repeat the monitoring run on a schedule (RG-10).

The last run is read from the audit trail, so a restart neither repeats nor skips one, and a run a
person starts by hand counts too. A failure is recorded and retried; it never stops the app.
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any

from riskguard.observability.audit import AuditOutcome
from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.schemas.common import utcnow
from riskguard.store import Store
from riskguard.usecases.monitoring.service import MonitoringRun, run_monitoring

RETRY = timedelta(minutes=15)
_log = logging.getLogger(__name__)


class MonitoringSchedule:
    def __init__(
        self, store: Store, tenant_id: str, every: timedelta, as_of: date,
        tracer: Tracer | None = None,
    ) -> None:  # fmt: skip
        if every <= timedelta(0):
            raise ValueError("the interval must be positive")
        self.store, self.tenant_id, self.every, self.as_of = store, tenant_id, every, as_of
        self.tracer = tracer or NoopTracer()
        self._retry_at: datetime | None = None

    def last_run(self) -> datetime | None:
        times = [
            e.timestamp
            for e in self.store.audit.events
            if e.action == "monitoring.run"
            and e.tenant_id == self.tenant_id
            and e.outcome is AuditOutcome.SUCCEEDED
        ]
        return max(times, default=None)

    def next_run(self, now: datetime) -> datetime:
        last = self.last_run()
        due = last + self.every if last else now
        return max(due, self._retry_at) if self._retry_at else due

    def tick(self, now: datetime) -> MonitoringRun | None:
        """Run once if a run is due."""
        if now < self.next_run(now):
            return None
        try:
            result = run_monitoring(self.store, self.tenant_id, self.as_of, tracer=self.tracer)
        except Exception as exc:
            self._retry_at = now + RETRY
            _log.warning("scheduled monitoring failed: %s", type(exc).__name__)
            self.store.audit.append(
                tenant_id=self.tenant_id, case_id=None, actor_id="scheduler",
                actor_role="monitoring", action="monitoring.run", outcome=AuditOutcome.FAILED,
                details={"error": type(exc).__name__},
            )  # fmt: skip
            return None
        self._retry_at = None
        self.tracer.flush()
        return result

    def status(self, now: datetime) -> dict[str, Any]:
        last = self.last_run()
        return {
            "every_hours": self.every.total_seconds() / 3600,
            "last_run": last.isoformat() if last else None,
            "next_run": self.next_run(now).isoformat(),
        }

    def start(self, stop: threading.Event, poll_seconds: float = 60) -> threading.Thread:
        def loop() -> None:
            while not stop.is_set():
                try:
                    self.tick(utcnow())
                except Exception:  # even recording the failure failed; try again next time
                    _log.exception("the monitoring schedule could not run")
                stop.wait(poll_seconds)

        thread = threading.Thread(target=loop, name="monitoring-schedule", daemon=True)
        thread.start()
        return thread
