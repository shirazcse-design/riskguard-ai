# ADR-0001: One agent inside a custom deterministic harness

**Status:** Accepted, 2026-12-23

**Decision.** Run one tool-using agent per case, driven by a Python state machine. Each use case is a specification (prompt, tools, output schema, checks, budget) for that one harness.

**Why.** The PRD §4 workflow is known in advance; only the investigation step is adaptive. Budgets, permissions and approval must be code either way. One agent has fewer handoffs, costs less and leaves clearer traces.

**Trade-off.** We maintain checkpointing ourselves, and one context carries requirements, evidence and assessment.

**Revisit when** a multi-agent run on identical development cases improves success by at least 5 points, or cuts cost per success by at least 20%, with no safety regression.
