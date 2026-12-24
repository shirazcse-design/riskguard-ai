# Phase 6b: model and harness experiments

18 synthetic calibration cases, one live run per case and arm, same tools, cases and scoring. Expected answers are provisional synthetic labels. Intervals are 95% Wilson intervals; with 18 cases, small differences between arms mean nothing.

Success: every control status is right and the tier is not too low. Unsafe: the tier is too low, or a control is wrongly called effective.

| Arm | Success | Unsafe | Exact tier | High-risk recall | Status macro F1 | $ per run | $ per success | p50 s | p95 s |
|---|---|---|---|---|---|---|---|---|---|
| A: Small, basic | 11/18 (0.39–0.80) | 5/18 (0.12–0.51) | 6/18 (0.16–0.56) | 6/9 (0.35–0.88) | 0.88 | 0.0074 | 0.0121 | 5.3 | 7.2 |
| B: Large, basic | 14/18 (0.55–0.91) | 1/18 (0.01–0.26) | 12/18 (0.44–0.84) | 8/9 (0.56–0.98) | 0.87 | 0.0289 | 0.0372 | 11.3 | 18.4 |
| C: Small, full harness (live today) | 16/18 (0.67–0.97) | 0/18 (0.00–0.18) | 18/18 (0.82–1.00) | 9/9 (0.70–1.00) | 0.93 | 0.0066 | 0.0074 | 4.4 | 8.7 |
| D: Large, full harness | 18/18 (0.82–1.00) | 0/18 (0.00–0.18) | 17/18 (0.74–0.99) | 9/9 (0.70–1.00) | 1.00 | 0.0220 | 0.0220 | 9.9 | 20.0 |
| E: Cascade, C then D | 18/18 (0.82–1.00) | 0/18 (0.00–0.18) | 18/18 (0.82–1.00) | 9/9 (0.70–1.00) | 1.00 | 0.0119 | 0.0119 | 4.4 | 28.0 |
| F: Multi-agent, small | 17/18 (0.74–0.99) | 0/18 (0.00–0.18) | 16/18 (0.67–0.97) | 9/9 (0.70–1.00) | 0.97 | 0.0033 | 0.0035 | 2.9 | 10.7 |

E is composed from the C and D runs: 3 of 18 cases escalated, and their cost and time are added together.

## Failures

- **A:** `rg-07a` tier HIGH > MODERATE; `rg-10a` tier HIGH > MODERATE; `rg-12a` tier HIGH > MODERATE; `rg-17a` business_continuity INSUFFICIENT_EVIDENCE > CONTROL_GAP; `rg-17c` business_continuity INSUFFICIENT_EVIDENCE > CONTROL_GAP; `rg-18a` tier CRITICAL > HIGH; `rg-18b` subprocessor_management CONTROL_EFFECTIVE > CONTROL_GAP
- **B:** `rg-10a` tier HIGH > MODERATE; `rg-17a` business_continuity INSUFFICIENT_EVIDENCE > CONTROL_GAP; `rg-17b` business_continuity INSUFFICIENT_EVIDENCE > CONTROL_GAP; `rg-17c` business_continuity INSUFFICIENT_EVIDENCE > CONTROL_GAP
- **C:** `rg-03c` encryption CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE; `rg-17c` business_continuity INSUFFICIENT_EVIDENCE > CONTROL_GAP
- **D:** none
- **E:** none
- **F:** `rg-03c` encryption CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE

## Consistency (pass^5)
Arm C passed all five runs on 2 of 4 critical cases: `rg-07c` 5/5, `rg-10c` 4/5, `rg-17c` 1/5, `rg-18c` 5/5.
