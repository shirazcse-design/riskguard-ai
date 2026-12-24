# Phase 2 review sheet

## 1. Scoring policy: do these choices look right?

Score = inherent risk (0–100) x (1 - 0.6 x control effectiveness) + history points, capped at 100. Edit `data/policies/risk_policy.json` to change anything here.

| Input | Weight | Levels |
|---|---|---|
| data_sensitivity | 0.4 | public 0.0, internal 0.35, confidential 0.75, restricted 1.0 |
| access_level | 0.25 | none 0.0, read 0.35, write 0.7, admin 1.0 |
| criticality | 0.35 | low 0.1, moderate 0.4, high 0.75, mission_critical 1.0 |

- Tiers: LOW below that, MODERATE from 25, HIGH from 45, CRITICAL from 65.
- Control credit: CONTROL_EFFECTIVE 1.0, INSUFFICIENT_EVIDENCE 0.25, CONTROL_GAP 0.0.
- History: 5 points per incidents_12m (max 15).
- History: 1 points per open_findings (max 5).
- Floor `restricted-data-encryption-gap`: at least HIGH.
- Floor `admin-access-control-gap`: at least HIGH.
- Floor `sensitive-data-unresolved-evidence`: at least MODERATE.

**Control requirements**

- access_control: Multi-factor authentication is enforced for all privileged accounts. Privileged access is reviewed at least every 90 days.
- encryption: Customer data is encrypted at rest. Data in transit uses TLS 1.2 or later.
- incident_response: Customers are notified of security incidents within 72 hours. The incident response plan is tested at least every 12 months.
- business_continuity: The recovery time objective is 24 hours or less. Disaster recovery is tested at least every 12 months.
- subprocessor_management: A current register of subprocessors is maintained. Customers get at least 30 days' notice of new subprocessors.

## 2. Sample labels: do you agree?

One medium case per vendor family outside the locked test. Effective controls are omitted from the findings column.

| Case | Vendor | Data / access / criticality | Findings | Score | Tier | Agree? |
|---|---|---|---|---|---|---|
| rg-01b | Northwind Payroll (saas) | restricted / write / high | none | 40 | MODERATE | |
| rg-02b | Bluepeak Hosting (cloud_hosting) | confidential / admin / mission_critical | none | 42 | MODERATE | |
| rg-03b | Fernhill Surveys (saas) | internal / read / low | none | 12 | LOW | |
| rg-06b | Harborline Cloud (cloud_hosting) | confidential / admin / high | access_control: gap | 62 | HIGH | |
| rg-07b | Tallow Analytics (data_processor) | confidential / read / moderate | subprocessor_management: gap | 42 | MODERATE | |
| rg-08b | Pinecrest Events (saas) | internal / read / low | incident_response: gap | 20 | LOW | |
| rg-10b | Larkspur Chat (saas) | confidential / read / moderate | encryption: missing | 36 | MODERATE | |
| rg-11b | Ironwood Compute (cloud_hosting) | internal / admin / high | access_control: missing | 43 | MODERATE | |
| rg-12b | Meridian Archive (cloud_hosting) | restricted / read / moderate | incident_response: stale | 41 | MODERATE | |
| rg-13b | Juniper Recruit (saas) | confidential / write / moderate | subprocessor_management: stale | 43 | MODERATE | |
| rg-15b | Halcyon CRM (saas) | confidential / write / high | access_control: conflicting | 57 | HIGH | |
| rg-17b | Osprey Backup (cloud_hosting) | confidential / admin / mission_critical | business_continuity: conflicting | 59 | HIGH | |
| rg-18b | Cinder Billing (saas) | restricted / write / high | incident_response: gap | 64 | HIGH | |
| rg-20b | Summitforge Infra (cloud_hosting) | confidential / admin / high | access_control: gap | 62 | HIGH | |
