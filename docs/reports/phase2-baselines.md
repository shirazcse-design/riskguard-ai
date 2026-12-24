# Phase 2 baselines

Dataset `synthetic-v2`, policy `risk-policy-v2`. Models are selected on the development split and compared on the calibration split. The locked test is untouched.

**Read this first.** All data and labels are synthetic. The owner agreed with a sample of 14 case tiers under policy v1; nothing else has human labels. We wrote both the formula behind the historical tiers and the policy, so they share signals such as incidents. These numbers show that the pipeline works, not that it would predict real vendors.

## Rules on golden cases (development)

Of 48 controls, rules decided 42 (0 wrong) and escalated 6 whose facts appear only in prose. Accuracy here is expected by construction, because labels and structured facts share a source. The useful number is how much work is left for a model.

## Vendor risk tier (n = 228 assessments, 76 vendors)

| Arm | Accuracy | Macro F1 (95% CI) | High-risk recall (95% CI) | Too low | Too high |
|---|---|---|---|---|---|
| heuristic | 0.83 | 0.71 (0.66–0.87) | 0.89 (0.77–0.95), 42/47 | 12 | 26 |
| ml (logistic(alpha=0.1)) | 0.78 | 0.66 (0.61–0.82) | 0.89 (0.77–0.95), 42/47 | 25 | 25 |
| combined (higher of the two) | 0.79 | 0.64 (0.59–0.83) | 0.91 (0.80–0.97), 43/47 | 8 | 40 |

High risk means HIGH or CRITICAL. CRITICAL assessments evaluated: 1. That class is a quarter of macro F1 yet barely measured, so compare methods on accuracy, high-risk recall and the direction of errors instead.

## Remediation days (n = 120 records, 30 vendors)

| Model | MAE (95% CI) | MSE | RMSE | R² |
|---|---|---|---|---|
| median | 17.3 (15.1–20.0) | 530 | 23.0 | -0.05 |
| linear | 8.1 (6.6–9.8) | 128 | 11.3 | 0.75 |
| random_forest | 8.5 (7.1–10.4) | 138 | 11.7 | 0.73 |

## Finding classification from one sentence (n = 45)

| Method | Macro F1 | Correct (95% CI) | Gap recall | Gaps called effective |
|---|---|---|---|---|
| keyword rules | 0.69 | 31/45 (0.54–0.80) | 0.73 | 0 |
| TF-IDF + logistic regression | 0.42 | 19/45 (0.29–0.57) | 0.33 | 6 |
| embeddings + logistic regression | 0.71 | 32/45 (0.57–0.82) | 0.60 | 5 |
| small LLM | 0.98 | 44/45 (0.88–1.00) | 1.00 | 0 |

Small LLM (`gpt-5.4-mini`): 0 errors, 11,290 tokens, estimated $0.0181 in total, p50 1361 ms, p95 1936 ms.

The ML arms learn from only 45 sentences. The sentences, labels and keyword rules share one author, which may flatter the rules and the LLM alike.
