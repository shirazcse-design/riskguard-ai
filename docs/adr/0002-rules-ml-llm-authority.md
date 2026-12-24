# ADR-0002: Rules set the floor, models assist, humans decide

**Status:** Accepted, 2026-12-23

**Decision.** Rules run first and set the minimum risk tier. ML and LLM layers may raise a concern but never lower a tier. Escalation records its reason. Only a human can finalize or override.

**Why.** Thresholds, expiry and authorization need to be exact and auditable. A model error should cost reviewer time, not hide a risk.

**Trade-off.** More false alarms reach reviewers. The override rate will show whether the floor is too strict.
