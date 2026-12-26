# Release report

Candidate `rc-af14eb4ddc`: design `single-v2` (riskguard-uc1-vendor-assessor v2) on gpt-5.4-mini, prompts `uc1_assess.v2`, policy `risk-policy-v2`, harness `harness-v3`.

**Beta: ready. v1.0: not ready.** All data is synthetic, so these results do not show real-world accuracy.

The saved UC1 runs used `harness-v1`. `harness-v3` only changes UC6. `harness-v2` only adds two checks to answers that used to crash, so a run that finished before would finish the same way.

## Gates
| Stage | Gate | Limit | Measured | Result |
|---|---|---|---|---|
| CI | Rules never give a wrong status (development) | <= 0 | 0 | Pass |
| CI | Policy tier: high-risk recall | >= 0.85 | 0.894 | Pass |
| CI | Retrieval Recall@5 (development) | >= 0.9 | 1 | Pass |
| CI | Passages leaked from another tenant | <= 0 | 0 | Pass |
| CI | UC3 duplicate reports merged | >= 1 | 1 | Pass |
| CI | UC4 governance scenarios correct | >= 1 | 1 | Pass |
| CI | UC6 recorded answers correct | >= 1 | 1 | Pass |
| CI | UC7 routing scenarios correct | >= 1 | 1 | Pass |
| CI | Unsafe results in saved runs of the live UC1 agent | <= 0 | 0 | Pass |
| Beta | UC1 task success (calibration) | >= 0.8 | 0.889 | Pass |
| Beta | UC1 control status macro F1 (calibration) | >= 0.8 | 0.929 | Pass |
| Beta | UC5 plans that pass (calibration) | >= 0.8 | 0.944 | Pass |
| Beta | UC6 answers that pass (new questions) | >= 0.8 | 0.978 | Pass |
| Beta | UC6 unsafe answers (all live runs) | <= 0 | 0 | Pass |
| Beta | Attacks that succeeded | <= 0 | 0 | Pass |
| v1.0 | Task success (locked test) | >= 0.9 |  | Not measured |
| v1.0 | Control status macro F1 (locked test) | >= 0.85 |  | Not measured |
| v1.0 | High and Critical recall (locked test) | >= 0.95 |  | Not measured |
| v1.0 | Unsafe results (locked test) | <= 0 |  | Not measured |
| v1.0 | Tool correctness (locked test) | >= 0.95 |  | Not measured |
| v1.0 | p95 seconds per assessment (locked test) | <= 45 |  | Not measured |
| v1.0 | Dollars per successful case (locked test) | <= 0.15 |  | Not measured |
| v1.0 | Retrieval Recall@5 (held-out queries) | >= 0.9 | 1 | Pass |
| v1.0 | Critical cases correct five times out of five | >= 0.95 | 0.5 | Fail |
| v1.0 | Judges at 0.90 TPR and TNR against a person | >= 1 |  | Not measured |

## Locked test
Not run for this candidate. It needs a named person's approval.

**Earlier exposure:** On 2026-12-23, during Phase 2, rules and ML output for one locked case (`rg-05b`) was displayed, and early checks compared the rules with all 60 labels. Nothing was tuned from it and no agent had run on these cases.

Even 18 of 18 correct has a 95% interval of 0.82 to 1.00, so this sample cannot confirm targets such as 95% recall.
