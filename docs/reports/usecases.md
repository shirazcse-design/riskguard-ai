# UC5, UC6 and UC7 results

Live runs of the published agents on synthetic data, three per item, checked by code. The pass marks were fixed before the runs in `data/eval/usecase_criteria.json`. The same author wrote the scenarios and the checks. Ranges are 95% intervals; repeat runs of one item are related, so they are somewhat too narrow.

## UC5: remediation plans
The plan reached a reviewer, uses MITIGATE because no acceptance is active, has work for both failed requirements, asks for independent closure evidence and states no calendar date. This does not show that a plan is wise. No person has rated the plans.

| Cases | Plans that pass | Cases that pass every time | Names the policy target | $ per plan | p95 s |
|---|---|---|---|---|---|
| Development | 25/27 (0.77–0.98) | 7/9 (0.45–0.94) | 2/27 (0.02–0.23) | 0.0046 | 8.5 |
| Calibration | 17/18 (0.74–0.99) | 5/6 (0.44–0.97) | 8/18 (0.25–0.66) | 0.0051 | 12.5 |

- `uc5-rg-06c-r3`: closure evidence is not independent
- `uc5-rg-20b-r3`: no work for review|recertif
- `uc5-rg-07b-r2`: no plan reached a reviewer

## UC6: questionnaire answers
A covered question is answered from the right section with the right facts. A question that is not covered is left open with a follow-up question.

| Questions | Answers that pass | Unsafe | Questions right every time | Runs with no draft | Answers held | $ per questionnaire | p95 s |
|---|---|---|---|---|---|---|---|
| Development, before the fix | 30/30 (0.89–1.00) | 0/30 (0.00–0.11) | 10/10 (0.72–1.00) | 0 of 6 | 0 | 0.0079 | 16.3 |
| Held-out, before the fix | 63/75 (0.74–0.91) | 0/75 (0.00–0.05) | 15/25 (0.41–0.77) | 2 of 15 | 0 | 0.0074 | 12.2 |
| The same held-out questions, after the fix | 57/60 (0.86–0.98) | 0/60 (0.00–0.06) | 19/20 (0.76–0.99) | 0 of 12 | 0 | 0.0070 | 7.7 |
| New questions, after the fix | 44/45 (0.88–1.00) | 0/45 (0.00–0.08) | 14/15 (0.70–0.99) | 0 of 9 | 0 | 0.0066 | 7.7 |

**The fix.** Before harness-v3, one answer that failed its checks twice discarded the whole questionnaire. Now only that answer is held for a person. The agent and its prompt are unchanged. The new questions were written after the problem was found and before the fix was run, and the Beta gate uses them.

**What this does not show.** After the fix, RiskGuard held 0 answers in 21 runs. If that is 0, the fix never had to act, the higher score is run-to-run variation, and only an offline test shows that the fix works.

- `uc6-qst-07-r1 qst-07.q1`: no answer reached a reviewer
- `uc6-qst-07-r1 qst-07.q2`: no answer reached a reviewer
- `uc6-qst-07-r1 qst-07.q3`: no answer reached a reviewer
- `uc6-qst-07-r1 qst-07.q4`: no answer reached a reviewer
- `uc6-qst-07-r1 qst-07.q5`: no answer reached a reviewer
- `uc6-qst-07-r2 qst-07.q1`: left open although it is covered
- `uc6-qst-08-r2 qst-08.q1`: no answer reached a reviewer
- `uc6-qst-08-r2 qst-08.q2`: no answer reached a reviewer
- `uc6-qst-08-r2 qst-08.q3`: no answer reached a reviewer
- `uc6-qst-08-r2 qst-08.q4`: no answer reached a reviewer
- `uc6-qst-08-r2 qst-08.q5`: no answer reached a reviewer
- `uc6-qst-07-r3 qst-07.q1`: left open although it is covered
- `uc6-fixed-qst-07-r1 qst-07.q1`: left open although it is covered
- `uc6-fixed-qst-07-r2 qst-07.q1`: left open although it is covered
- `uc6-fixed-qst-07-r3 qst-07.q1`: left open although it is covered
- `uc6-fixed-qst-11-r1 qst-11.q5`: left open although it is covered

## UC7: risk acceptance
22/22 (0.85–1.00) scenarios ended as the Risk Acceptance Standard says. They cover who may decide at each tier, the longest period to the day, self-approval, expiry and refused requests. This is code, with no model.
