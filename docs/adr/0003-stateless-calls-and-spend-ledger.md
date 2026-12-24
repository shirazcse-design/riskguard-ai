# ADR-0003: Stateless model calls behind a spend ledger

**Status:** Accepted, 2026-12-23

**Decision.** Send the full conversation on each turn with provider storage off. Reserve the worst-case cost in SQLite before each attempt, then settle to actual usage. Refuse any call that could pass $10 in total.

**Why.** Worst-case cost is only computable when the full input is known. The harness also keeps complete checkpoints, and no conversation is stored by the provider.

**Trade-off.** Input tokens grow with each turn, partly offset by prompt caching. Timeouts and server errors keep their full reservation, so the ledger can overstate spend.

**Limits.** The ledger uses list-price estimates and covers only calls made through RiskGuard. The Azure invoice is authoritative.
