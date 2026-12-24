# Phase 5 baselines

Data: `synthetic-v2`, synthetic. The same author wrote the scenarios and the rules, so these results show that the code does what was intended, not how it would do on real vendors or agents. Locked data was not used.

## UC3: unusual activity
Isolation Forest was fitted on development vendors without labels. The fixed threshold alerts when a measure is 3 times, or a third of, the vendor's trailing median.

| Split | Method | Precision@k | Alerts | Correct alerts | False alerts | Weeks |
|---|---|---|---|---|---|---|
| development | fixed threshold | 18 of 27 (95% CI 0.48–0.81) | 37 | 21 | 16 | 486 |
| development | isolation forest | 23 of 27 (95% CI 0.68–0.94) | 20 | 19 | 1 | 486 |
| calibration | fixed threshold | 6 of 17 (95% CI 0.17–0.59) | 16 | 6 | 10 | 306 |
| calibration | isolation forest | 10 of 17 (95% CI 0.36–0.78) | 5 | 4 | 1 | 306 |

k is the number of injected anomalies. On calibration the forest raised 1 false alert(s) against 10, but its alerts caught only 4 of 17 anomalies. The precision@k intervals overlap, so the ranking difference is not established.

## UC3: duplicate reports
18 reports became 12 events; 12 expected.

## UC4: agent manifests
All gaps and missing evidence matched on 15 of 15 (95% CI 0.80–1.00) scenarios.

## UC6: recorded live answers
Right source, or a correct refusal, on 10 of 10 (95% CI 0.72–1.00) development questions, from one run of each questionnaire.

UC5 has no quality measure yet. Its plans pass code checks only.
