"""UC3: monitoring run, duplicate handling, reassessment queue and closure checks (RG-10).

    .venv/bin/python -m riskguard.usecases.monitoring.service    # one run; safe to schedule

Rules decide what triggers a reassessment. Unusual activity only asks a person to look. A run can
be repeated at any time without creating anything twice.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import StrEnum

from riskguard.datagen.build import load
from riskguard.datagen.monitoring import EventType, VendorEvent
from riskguard.guardrails.authorization import Action, RequestContext, require
from riskguard.harness.agent_run import AlreadyInReview
from riskguard.ml import anomaly
from riskguard.observability.audit import AuditOutcome
from riskguard.observability.tracing import NoopTracer, Tracer
from riskguard.rules.engine import assess_control
from riskguard.rules.treatment import add_business_days, treatment_policy
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.risk import (
    CaseFile,
    ControlFamily,
    EvidenceRecord,
    FindingStatus,
    RiskTier,
)
from riskguard.store import Store
from riskguard.usecases.tiers import vendor_tiers


class Alert(StrictModel):
    alert_id: Identifier
    vendor_id: Identifier
    kind: str  # an event type, or "unusual_activity"
    first_seen: date
    event_ids: list[Identifier] = []  # the first report, then linked duplicates
    confirmed: bool
    summary: str
    tier: RiskTier
    review_by: date
    needs_reassessment: bool
    reason: str
    reassessment_case_id: Identifier | None = None


class MonitoringRun(StrictModel):
    as_of: date
    reports_read: int
    duplicates_linked: int
    alerts: int
    new_alerts: int
    reassessments_queued: int


def group_events(events: list[VendorEvent]) -> list[list[VendorEvent]]:
    """Reports on one vendor and event type within 7 days of the first are one event."""
    window = timedelta(days=treatment_policy().duplicate_event_days)
    groups: list[list[VendorEvent]] = []
    latest: dict[tuple[str, str], list[VendorEvent]] = {}
    for event in sorted(events, key=lambda e: (e.occurred_on, e.event_id)):
        key = (event.vendor_id, event.event_type.value)
        group = latest.get(key)
        if group and event.occurred_on - group[0].occurred_on <= window:
            group.append(event)
        else:
            latest[key] = [event]
            groups.append(latest[key])
    return groups


def reassessment_trigger(kind: EventType, confirmed: bool, tier: RiskTier) -> tuple[bool, str]:
    if kind is EventType.SECURITY_INCIDENT:
        if confirmed:
            return True, "Confirmed security incident."
        return False, "Not confirmed yet. Look into it before reassessing."
    if kind is EventType.CERTIFICATE_EXPIRED:
        if tier.rank >= RiskTier.HIGH.rank:
            return True, f"Expired certificate on a {tier.value.capitalize()} vendor."
        return False, "Expired certificate, but the vendor is below High."
    if kind is EventType.OWNERSHIP_CHANGE:
        return True, "Change of ownership."
    return False, "Negative audit result. Review the finding."


def run_monitoring(
    store: Store, tenant_id: str, as_of: date, *, actor_id: str = "scheduler",
    tracer: Tracer | None = None,
) -> MonitoringRun:  # fmt: skip
    tracer = tracer or NoopTracer()
    policy, tiers = treatment_policy(), vendor_tiers(store, tenant_id)
    with (
        tracer.trace_attributes(trace_name="uc3.monitoring", tags=["uc3"]),
        tracer.span("uc3-monitoring", input={"as_of": as_of.isoformat()}) as root,
    ):
        events = [
            e
            for e in load("vendor_events")
            if e.tenant_id == tenant_id and e.vendor_id in tiers and e.occurred_on <= as_of
        ]
        alerts = []
        with tracer.span("rules.group_events", as_type="guardrail"):
            for group in group_events(events):
                first = group[0]
                tier = tiers[first.vendor_id]
                confirmed = any(e.confirmed for e in group)
                needed, reason = reassessment_trigger(first.event_type, confirmed, tier)
                alerts.append(
                    Alert(
                        alert_id=f"alert-{first.event_id}",
                        vendor_id=first.vendor_id,
                        kind=first.event_type.value,
                        first_seen=first.occurred_on,
                        event_ids=[e.event_id for e in group],
                        confirmed=confirmed,
                        summary=first.summary,
                        tier=tier,
                        review_by=add_business_days(
                            first.occurred_on, policy.alert_business_days[tier]
                        ),
                        needs_reassessment=needed,
                        reason=reason,
                    )
                )
        with tracer.span("ml.unusual_activity", as_type="tool"):
            rows = [r for r in load("vendor_activity") if r.vendor_id in tiers and r.week <= as_of]
            data = anomaly.with_features(rows)
            scores = anomaly.forest_scores([f for _, f in data]) if data else []
            cutoff = anomaly.trained()[1]
            for (row, _), score in zip(data, scores, strict=True):
                if score < cutoff:
                    continue
                tier = tiers[row.vendor_id]
                alerts.append(
                    Alert(
                        alert_id=f"alert-{row.vendor_id}-{row.week.isoformat()}",
                        vendor_id=row.vendor_id,
                        kind="unusual_activity",
                        first_seen=row.week,
                        confirmed=False,
                        summary=f"{row.logins:,} logins, {row.failed_logins:,} failed logins and "
                        f"{row.data_out_gb:,.0f} GB sent out in one week.",
                        tier=tier,
                        review_by=add_business_days(row.week, policy.alert_business_days[tier]),
                        needs_reassessment=False,
                        reason="Unusual for this vendor. A prompt to look, not proof of a problem.",
                    )
                )
        new = 0
        with store.transaction():
            for alert in alerts:
                saved = store.get_item(tenant_id, "alert", alert.alert_id)
                if saved is None:
                    new += 1
                else:  # keep the link to a case that was already opened
                    alert.reassessment_case_id = Alert.model_validate_json(
                        saved
                    ).reassessment_case_id
                store.save_item(
                    tenant_id, "alert", alert.alert_id, alert.vendor_id, alert.model_dump_json()
                )
            result = MonitoringRun(
                as_of=as_of,
                reports_read=len(events),
                duplicates_linked=sum(max(0, len(a.event_ids) - 1) for a in alerts),
                alerts=len(alerts),
                new_alerts=new,
                reassessments_queued=sum(
                    a.needs_reassessment and a.reassessment_case_id is None for a in alerts
                ),
            )
            store.audit.append(
                tenant_id=tenant_id, case_id=None, actor_id=actor_id, actor_role="monitoring",
                action="monitoring.run", outcome=AuditOutcome.SUCCEEDED,
                details=result.model_dump(mode="json"),
            )  # fmt: skip
        root.update(output=result.model_dump(mode="json"))
    return result


# --- closure (Remediation Standard, section 4) ---


class ClosureOutcome(StrEnum):
    CLOSED = "CLOSED"
    REOPENED = "REOPENED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class ClosureCheck(StrictModel):
    outcome: ClosureOutcome
    reason: str
    evidence_id: Identifier


def verify_closure(
    file: CaseFile,
    control: ControlFamily,
    evidence: EvidenceRecord,
    *,
    found_on: datetime,
    checked_at: datetime,
    owner_id: str,
    verifier_id: str,
) -> ClosureCheck:
    """Closed only when new independent evidence shows the control works now."""

    def result(outcome: ClosureOutcome, reason: str) -> ClosureCheck:
        return ClosureCheck(outcome=outcome, reason=reason, evidence_id=evidence.evidence_id)

    if verifier_id == owner_id:
        return result(ClosureOutcome.REOPENED, "The owner cannot verify their own work.")
    if evidence.observed_at <= found_on:
        return result(ClosureOutcome.REOPENED, "The evidence is older than the finding.")
    outcome = assess_control(file.case, control, [evidence], checked_at)
    if outcome.finding is None:
        return result(ClosureOutcome.NEEDS_REVIEW, "A person must read this evidence.")
    if outcome.finding.status is FindingStatus.CONTROL_EFFECTIVE:
        return result(ClosureOutcome.CLOSED, "New independent evidence shows the control works.")
    if outcome.finding.status is FindingStatus.CONTROL_GAP:
        return result(ClosureOutcome.REOPENED, outcome.finding.rationale)
    return result(
        ClosureOutcome.REOPENED, "This is not current independent evidence that the fix works."
    )


def open_reassessment(store: Store, context: RequestContext, alert_id: str, case_id: str) -> Alert:
    """Link a new case to the alert that asked for it."""
    principal = context.principal
    require(principal, Action.CREATE_CASE, tenant_id=principal.tenant_id, case_id=None)
    with store.transaction():
        body = store.get_item(principal.tenant_id, "alert", alert_id)
        if body is None:
            raise LookupError("the alert was not found")
        alert = Alert.model_validate_json(body)
        if alert.reassessment_case_id:
            raise AlreadyInReview("a reassessment case is already open for this alert")
        alert.reassessment_case_id = case_id
        store.save_item(
            principal.tenant_id, "alert", alert_id, alert.vendor_id, alert.model_dump_json()
        )
        store.audit.append(
            tenant_id=principal.tenant_id, case_id=case_id, actor_id=principal.principal_id,
            actor_role=principal.role.value, action="monitoring.reassess",
            outcome=AuditOutcome.SUCCEEDED, details={"alert_id": alert_id},
        )  # fmt: skip
    return alert


def main() -> int:
    from riskguard.datagen.monitoring import LAST_WEEK
    from riskguard.store import seed_demo
    from riskguard.usecases.assessment.service import STORE_PATH

    result = run_monitoring(seed_demo(Store(STORE_PATH)), "tenant-acme", LAST_WEEK)
    print(result.model_dump_json(indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
