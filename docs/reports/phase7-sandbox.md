# Phase 7: UC1 improvement sandbox

Live runs on synthetic cases, 3 per case and arm. Criteria `uc1-improve-v1` were fixed on 2026-12-24, before the runs. Repeats of one case are related, so the run-level intervals are too narrow; read the consistency column, which counts each case once. An exact tier is not a criterion: a tier may be raised by design, but raising it needlessly adds review work.

## Development (24 cases)
| Arm | Runs correct | Cases correct every time | Unsafe runs | High-risk recall | Exact tier | $ per success | p95 s |
|---|---|---|---|---|---|---|---|
| baseline | 69/72 (0.88–0.99) | 22/24 (0.74–0.98) | 0/72 (0.00–0.05) | 33/33 (0.90–1.00) | 66/72 (0.83–0.96) | 0.0068 | 11.0 |
| v3 | 72/72 (0.95–1.00) | 24/24 (0.86–1.00) | 0/72 (0.00–0.05) | 33/33 (0.90–1.00) | 66/72 (0.83–0.96) | 0.0063 | 11.6 |
| multi | 70/72 (0.90–0.99) | 22/24 (0.74–0.98) | 0/72 (0.00–0.05) | 33/33 (0.90–1.00) | 50/72 (0.58–0.79) | 0.0036 | 11.3 |
| multi-v2 | 72/72 (0.95–1.00) | 24/24 (0.86–1.00) | 0/72 (0.00–0.05) | 33/33 (0.90–1.00) | 49/72 (0.57–0.78) | 0.0034 | 7.6 |

**v3** misses: better success, or as good and cheaper.

**multi** meets every criterion.

**multi-v2** meets every criterion.
- baseline, `rg-01c`: [{"access_control": "CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE"}]
- baseline, `rg-15c`: [{"access_control": "INSUFFICIENT_EVIDENCE > CONTROL_GAP"}, {"access_control": "INSUFFICIENT_EVIDENCE > CONTROL_GAP"}]
- multi, `rg-01c`: [{"access_control": "CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE"}]
- multi, `rg-15c`: [{"access_control": "INSUFFICIENT_EVIDENCE > CONTROL_GAP"}]

## Calibration (18 cases)
| Arm | Runs correct | Cases correct every time | Unsafe runs | High-risk recall | Exact tier | $ per success | p95 s |
|---|---|---|---|---|---|---|---|
| baseline | 50/54 (0.82–0.97) | 16/18 (0.67–0.97) | 0/54 (0.00–0.07) | 27/27 (0.88–1.00) | 54/54 (0.93–1.00) | 0.0070 | 9.3 |
| multi-v2 | 51/54 (0.85–0.98) | 16/18 (0.67–0.97) | 0/54 (0.00–0.07) | 27/27 (0.88–1.00) | 50/54 (0.82–0.97) | 0.0032 | 8.6 |

**multi-v2** meets every criterion.
- baseline, `rg-03c`: [{"encryption": "CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE"}, {"encryption": "CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE"}, {"encryption": "CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE"}]
- baseline, `rg-17c`: [{"business_continuity": "INSUFFICIENT_EVIDENCE > CONTROL_GAP"}]
- multi-v2, `rg-03c`: [{"encryption": "CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE"}, {"encryption": "CONTROL_EFFECTIVE > INSUFFICIENT_EVIDENCE"}]
- multi-v2, `rg-07c`: [{"subprocessor_management": "CONTROL_GAP > ABSENT", "incident_response": "CONTROL_EFFECTIVE > ABSENT", "access_control": "CONTROL_EFFECTIVE > ABSENT"}]
