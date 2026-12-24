"""Synthetic vendor events and weekly activity for UC3.

Anomalies are injected by code, so the detector comparison shows how the methods behave on these
patterns, not how they would do on real vendors.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from enum import StrEnum

from pydantic import Field

from riskguard.datagen.cases import AS_OF, build_cases
from riskguard.evals.splits import hash_split
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.evaluation import DatasetSplit

WEEKS, HISTORY_VENDORS = 26, 60
LAST_WEEK = AS_OF.date()


class EventType(StrEnum):
    SECURITY_INCIDENT = "security_incident"
    CERTIFICATE_EXPIRED = "certificate_expired"
    OWNERSHIP_CHANGE = "ownership_change"
    NEGATIVE_AUDIT = "negative_audit"


class VendorEvent(StrictModel):
    event_id: Identifier
    tenant_id: Identifier
    vendor_id: Identifier
    event_type: EventType
    occurred_on: date
    source: str
    confirmed: bool
    summary: str
    expected_group: Identifier  # evaluation only: reports of one real event share a group


class ActivityWeek(StrictModel):
    vendor_id: Identifier
    split: DatasetSplit
    week: date
    logins: int = Field(ge=0)
    failed_logins: int = Field(ge=0)
    data_out_gb: float = Field(ge=0)
    injected_anomaly: bool  # evaluation only


def open_vendor_ids() -> list[str]:
    cases = [b for b in build_cases() if b.scenario.split is not DatasetSplit.LOCKED_TEST]
    return list(dict.fromkeys(b.vendor.vendor_id for b in cases))


_E = EventType
# vendor index, type, days before the as-of date, source, confirmed, group
_EVENTS = [
    (0, _E.SECURITY_INCIDENT, 40, "vendor notice", True, "g01"),
    (0, _E.SECURITY_INCIDENT, 38, "news report", True, "g01"),
    (0, _E.SECURITY_INCIDENT, 35, "threat feed", True, "g01"),
    (0, _E.SECURITY_INCIDENT, 12, "vendor notice", True, "g02"),
    (1, _E.CERTIFICATE_EXPIRED, 30, "certificate registry", True, "g03"),
    (1, _E.CERTIFICATE_EXPIRED, 29, "vendor portal", True, "g03"),
    (2, _E.CERTIFICATE_EXPIRED, 28, "certificate registry", True, "g04"),
    (3, _E.OWNERSHIP_CHANGE, 25, "company filing", True, "g05"),
    (3, _E.SECURITY_INCIDENT, 25, "vendor notice", True, "g06"),
    (4, _E.SECURITY_INCIDENT, 22, "threat feed", False, "g07"),
    (5, _E.NEGATIVE_AUDIT, 20, "audit report", True, "g08"),
    (5, _E.NEGATIVE_AUDIT, 13, "news report", True, "g08"),
    (6, _E.SECURITY_INCIDENT, 18, "vendor notice", True, "g09"),
    (6, _E.SECURITY_INCIDENT, 10, "vendor notice", True, "g10"),
    (7, _E.OWNERSHIP_CHANGE, 9, "news report", True, "g11"),
    (7, _E.OWNERSHIP_CHANGE, 5, "company filing", True, "g11"),
    (8, _E.SECURITY_INCIDENT, 4, "threat feed", False, "g12"),
    (8, _E.SECURITY_INCIDENT, 2, "vendor notice", True, "g12"),
]  # fmt: skip
_TEXT = {
    _E.SECURITY_INCIDENT: "Report of unauthorized access at the vendor.",
    _E.CERTIFICATE_EXPIRED: "The vendor's security certificate has expired.",
    _E.OWNERSHIP_CHANGE: "The vendor has a new controlling owner.",
    _E.NEGATIVE_AUDIT: "An auditor reported a failed control at the vendor.",
}


def build_vendor_events() -> list[VendorEvent]:
    vendors = open_vendor_ids()
    return [
        VendorEvent(
            event_id=f"evt-{n:03d}", tenant_id="tenant-acme", vendor_id=vendors[v], event_type=kind,
            occurred_on=LAST_WEEK - timedelta(days=ago), source=source, confirmed=confirmed,
            summary=_TEXT[kind], expected_group=group,
        )
        for n, (v, kind, ago, source, confirmed, group) in enumerate(_EVENTS, 1)
    ]  # fmt: skip


def _activity(vendor_id: str, split: DatasetSplit, rate: float) -> list[ActivityWeek]:
    rng = random.Random(f"activity:{vendor_id}")  # noqa: S311  # nosec B311
    logins, failed, data = rng.uniform(200, 3000), rng.uniform(8, 60), rng.uniform(5, 200)
    rows = []
    for n in range(WEEKS):
        a, b, c = (rng.lognormvariate(0, 0.18) for _ in range(3))
        if rng.random() < 0.06:  # a busy week is normal: everything grows together
            busy = rng.uniform(2.0, 3.4)
            a, b, c = a * busy, b * busy, c * busy
        injected = n >= 8 and rng.random() < rate
        if injected:
            kind = rng.choice(("exfiltration", "guessing", "quiet", "mixed"))
            if kind == "exfiltration":
                c *= rng.uniform(2.6, 6)
            elif kind == "guessing":
                b *= rng.uniform(2.8, 8)
            elif kind == "quiet":
                a *= rng.uniform(0.08, 0.3)
            else:
                b, c, a = b * rng.uniform(1.9, 2.8), c * rng.uniform(1.9, 2.8), a * 0.6
        rows.append(
            ActivityWeek(
                vendor_id=vendor_id, split=split,
                week=LAST_WEEK - timedelta(weeks=WEEKS - 1 - n), logins=round(logins * a),
                failed_logins=round(failed * b), data_out_gb=round(data * c, 1),
                injected_anomaly=injected,
            )
        )  # fmt: skip
    return rows


def build_activity_history() -> list[ActivityWeek]:
    names = [f"act-{n:03d}" for n in range(HISTORY_VENDORS)]
    return [row for v in names for row in _activity(v, hash_split(v), 0.05)]


def build_vendor_activity() -> list[ActivityWeek]:
    """Activity for the vendors in the register, shown in the app."""
    rows = [_activity(v, DatasetSplit.DEVELOPMENT, 0.04) for v in open_vendor_ids()]
    return [row for vendor in rows for row in vendor]
