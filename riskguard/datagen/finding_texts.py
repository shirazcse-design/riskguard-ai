"""120 hand-written audit sentences: 5 control families x 3 labels x 8, no template variants.

Labels: E = shows the control working, G = shows a gap, U = cannot support either conclusion
(plans, claims, scope statements). They are written by the same author as the keyword rules, so
the comparison favours the rules somewhat; labels are provisional.
"""

from __future__ import annotations

from riskguard.evals.splits import stratified_split
from riskguard.schemas.common import Identifier, StrictModel
from riskguard.schemas.evaluation import DatasetSplit
from riskguard.schemas.risk import ControlFamily, FindingStatus

E, G, U = (
    FindingStatus.CONTROL_EFFECTIVE,
    FindingStatus.CONTROL_GAP,
    FindingStatus.INSUFFICIENT_EVIDENCE,
)

TEXTS: dict[ControlFamily, dict[FindingStatus, list[str]]] = {
    ControlFamily.ACCESS_CONTROL: {
        E: [
            "All 40 sampled administrators were prompted for a second factor before access was granted.",
            "Accounts of the 12 leavers tested had been disabled on their last working day.",
            "Quarterly recertification of elevated rights was complete for every quarter in the period.",
            "We attempted password-only sign-in to the console and it was refused each time.",
            "Role assignments for the sampled engineers matched the approved access matrix.",
            "Service account credentials were rotated on schedule throughout the audit window.",
            "Emergency access was used twice; both uses had tickets and were revoked the same day.",
            "Access requests in the sample carried manager approval dated before the grant.",
        ],
        G: [
            "Seven privileged accounts could sign in with a password alone.",
            "Three former employees retained active accounts for more than 60 days after departure.",
            "The most recent privileged access review took place fourteen months ago.",
            "A shared administrator login is used by the whole operations team.",
            "Developers hold standing write access to production databases with no approval on file.",
            "The exception list exempts the finance directors from the second-factor requirement.",
            "Default vendor credentials were still active on two network appliances.",
            "Nine of 30 access grants had been made before anyone approved them.",
        ],
        U: [
            "The company takes identity security extremely seriously.",
            "A project to introduce hardware keys is planned for next year.",
            "The access management policy was provided, but no system records were available.",
            "Identity controls were outside the scope of this engagement.",
            "Management stated that reviews happen regularly; supporting records were requested.",
            "The screenshot supplied shows a sign-in page without a date or system name.",
            "Access is granted in line with business need.",
            "Testing of administrator accounts will be performed in the next audit cycle.",
        ],
    },
    ControlFamily.ENCRYPTION: {
        E: [
            "Each of the 18 storage buckets inspected was protected with customer-managed keys.",
            "Connection attempts using retired protocols were rejected by the public endpoint.",
            "Key rotation logs show annual rotation for every master key in use.",
            "Database files copied to a test host could not be read without the key.",
            "Backup media examined on site were ciphered and their keys held separately.",
            "The scanner reported only modern cipher suites on all 26 external hosts.",
            "Laptops in the sample had full-disk protection switched on and reporting centrally.",
            "Field-level protection was verified for national identifiers in the records table.",
        ],
        G: [
            "Two reporting databases store client records in clear text.",
            "The legacy file gateway still negotiates TLS 1.0 with partners.",
            "Master keys have not been rotated since the platform launched in 2021.",
            "Nightly exports are sent to a partner over plain FTP.",
            "Encryption keys were found committed to a source code repository.",
            "Backups are written to portable drives with no protection applied.",
            "The certificate on the customer portal expired five weeks before our test.",
            "Decryption rights are granted to every member of the support team.",
        ],
        U: [
            "Data is protected using industry-standard methods.",
            "The vendor intends to migrate to managed keys during the coming year.",
            "An architecture diagram was shared, but it does not show how stored data is handled.",
            "Cryptographic controls are the responsibility of the hosting provider and were not tested.",
            "The questionnaire answer for this item was left blank.",
            "We were told a scan had been run, although the results were not made available.",
            "The marketing brochure describes bank-grade security.",
            "Key management procedures are being rewritten and a draft was not ready for review.",
        ],
    },
    ControlFamily.INCIDENT_RESPONSE: {
        E: [
            "Customers affected by the March incident were told within 30 hours of confirmation.",
            "The tabletop exercise in June involved legal, support and engineering, and actions were closed.",
            "On-call records show every critical alert acknowledged inside fifteen minutes.",
            "All four incidents in the period have completed root cause reports.",
            "The response plan was followed step by step in the incident we traced end to end.",
            "Contact lists were tested in August and all numbers connected.",
            "Forensic logs for the sampled event were preserved and hash-verified.",
            "Lessons from the spring outage were implemented and verified by internal audit.",
        ],
        G: [
            "Clients learned of the breach from a news article nine days after it was confirmed.",
            "No response exercise has been held since the plan was approved in 2023.",
            "The plan names an incident manager who left the company last year.",
            "Two of five security incidents were never recorded in the register.",
            "Alerts raised over the weekend went unread until Monday in each case sampled.",
            "Logs needed to investigate the event had been overwritten after three days.",
            "Contracts allow 72 hours for notice, but the vendor took 140.",
            "Corrective actions from the last major incident remain open eleven months later.",
        ],
        U: [
            "The vendor reports that it has never had an incident.",
            "A new response retainer is under negotiation.",
            "The response plan is confidential and could not be shown to the assessor.",
            "Staff are encouraged to report anything suspicious.",
            "The exercise report was mentioned in the interview but has not been received.",
            "Incident handling will be covered in the follow-up visit.",
            "The document provided is a template with no company details filled in.",
            "Notification times depend on the circumstances of each event.",
        ],
    },
    ControlFamily.BUSINESS_CONTINUITY: {
        E: [
            "Failover to the secondary region completed in 3 hours during the May test.",
            "Restores from backup succeeded for all ten samples chosen by the auditor.",
            "The continuity plan was exercised in September and met its recovery target.",
            "Replication lag stayed under one minute for the whole observation period.",
            "Power was cut to the primary site as a test and service continued without interruption.",
            "Every critical supplier has a tested alternative documented in the plan.",
            "Recovery of the billing platform was demonstrated to us in under six hours.",
            "Backup job reports show no failures in the last two quarters.",
        ],
        G: [
            "The last recovery exercise was abandoned after two days without restoring service.",
            "Backups for the document store have failed silently since February.",
            "Both copies of the data sit in the same building.",
            "It took four days to bring the platform back after the storage fault in April.",
            "There is no alternative site, and the lease on the only one ends this quarter.",
            "Disaster recovery was last tested in 2023.",
            "Three of ten restore attempts produced corrupted files.",
            "The recovery runbook refers to servers that were retired two years ago.",
        ],
        U: [
            "The platform is designed to be highly available.",
            "A second region is on the product roadmap.",
            "The continuity plan was supplied without its test results appendix.",
            "Recovery objectives are being reviewed with the business.",
            "The hosting provider advertises strong uptime figures.",
            "The test scheduled for this quarter had not happened at the time of our visit.",
            "Resilience was discussed at a high level only.",
            "The report provided covers a different product line.",
        ],
    },
    ControlFamily.SUBPROCESSOR_MANAGEMENT: {
        E: [
            "The register listed all 14 subprocessors that appear in accounts payable.",
            "Customers were emailed 45 days before the new analytics provider was engaged.",
            "Signed data protection terms were on file for each subprocessor sampled.",
            "Annual security reviews were completed for every fourth party in the high-risk group.",
            "Two objections from customers were logged and resolved before the change went live.",
            "Data location clauses matched the actual hosting regions for all samples.",
            "Off-boarded subprocessors supplied deletion certificates, which we inspected.",
            "The public list was updated on the same day as the internal register.",
        ],
        G: [
            "Payments were made to three data-handling firms that appear on no register.",
            "The new transcription provider began work before customers were told.",
            "No data protection terms exist with the offshore support contractor.",
            "The published list has not changed since 2022 although five providers were added.",
            "A subprocessor stores records in a region the contract prohibits.",
            "Security reviews of fourth parties stopped when the responsible manager left.",
            "Customers get two days' notice of changes, against the thirty days promised.",
            "Data held by a provider terminated last year has not been deleted.",
        ],
        U: [
            "The vendor works only with trusted partners.",
            "A supplier governance tool is being evaluated.",
            "The list of subprocessors is available on request; we have not yet received it.",
            "Fourth-party risk was excluded from the statement of work.",
            "Contracts are reviewed by the legal department.",
            "The register shown to us was undated and marked as a draft.",
            "The vendor believes its partners meet comparable standards.",
            "Notice periods will be defined in the next version of the agreement.",
        ],
    },
}  # fmt: skip


class FindingText(StrictModel):
    text_id: Identifier
    split: DatasetSplit
    control_family: ControlFamily
    label: FindingStatus
    text: str


def build_finding_texts() -> list[FindingText]:
    ids = {
        f"{family.value}.{label.value}": [f"{family.value}.{label.value}.{n}" for n in range(8)]
        for family, by_label in TEXTS.items()
        for label in by_label
    }
    splits = stratified_split(ids, {8: (3, 3, 2)})
    return [
        FindingText(
            text_id=(text_id := f"{family.value}.{label.value}.{n}"),
            split=splits[text_id],
            control_family=family,
            label=label,
            text=text,
        )
        for family, by_label in TEXTS.items()
        for label, texts in by_label.items()
        for n, text in enumerate(texts)
    ]
