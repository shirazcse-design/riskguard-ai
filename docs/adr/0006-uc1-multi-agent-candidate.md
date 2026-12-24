# ADR-0006: A multi-agent design for UC1

**Status:** Rejected by Shiraz Ahmed, 2026-12-24 (`imp-uc1-multi-v2`). The single agent stays live.

**Context.** [ADR-0001](0001-single-agent-in-a-custom-harness.md) said to revisit the single agent if a multi-agent run cut cost per success by at least 20% with no safety regression. It did.

**Candidate.** Rules still decide first. One specialist judges each control the rules leave open, and a lead writes the recommendation. Both are read-only and share one run's limits. The same code checks the result, and a person still decides.

**Measured on live runs, three per case**

| | Development, 24 cases | Calibration, 18 cases |
|---|---|---|
| Runs correct, today | 69 of 72 | 50 of 54 |
| Runs correct, candidate | 72 of 72 | 51 of 54 |
| Exact tier, today | 66 of 72 | 54 of 54 |
| Exact tier, candidate | 49 of 72 | 50 of 54 |
| Cost per success, today | $0.0068 | $0.0070 |
| Cost per success, candidate | $0.0034 | $0.0032 |

No run was unsafe. The candidate meets every criterion fixed before the runs.

In a separate name-change test on four of the harder development cases, both designs got 32 of 36 runs right. So the accuracy gain above did not repeat.

**Why it was rejected.** It is not clearly more accurate, and it saves about a third of a cent per assessment. In return it sets the tier too high more often, which sends more cases to the GRC leader. The criteria missed that, and changing them after seeing the results would defeat their purpose.

**Also tried.** Prompt v3 on the single agent got 72 of 72 development runs right and kept the tier exact in 66 of 72. It missed the criterion for a 5-point gain, which no candidate could reach from 69 of 72 without also being cheaper.

**Next cycle.** Fix new criteria first: consistency on conflicting evidence, and exact tier no lower than today. Then compare v3 with today's agent on new cases, because these ones have now been used several times.
