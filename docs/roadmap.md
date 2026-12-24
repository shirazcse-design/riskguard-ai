# Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Foundation: config, schemas, providers, tracing, guardrails, CI | Done |
| 2 | Synthetic data, rules, ML, UC2 scoring | Not started |
| 3 | RAG and MCP tools | Not started |
| 4 | UC1 assessment end to end, approval core, app shell | Not started |
| 5 | UC3–UC7 and dashboard pages | Not started |
| 6 | Trace labeling, judges, experiments, adversarial suite | Not started |
| 7 | One improvement cycle, locked test, container, demo | Not started |

UC1 and UC2 get full evaluation depth. UC3–UC7 each get one working workflow with code checks and a small scenario set.

## Resolved PRD conflicts
| PRD item | Resolution |
|---|---|
| §19 top-level `mcp/` shadows the MCP SDK | Everything lives in the `riskguard/` package |
| RG-08 locked scenarios in CI vs §11 once per candidate | CI runs golden development cases offline; the locked test has its own command |
| §6 Azure AI Search | Local vector store behind an interface; Azure adapter deferred |
| §6 compact transformer | Embeddings with logistic regression instead; transformer deferred |
| §13 RAGAS | Metrics implemented directly; RAGAS deferred |
| §14 v1.0 requires a cloud demo | Target is Beta plus a v1.0 release report |

## Open items
- Model prices are `UNVERIFIED_FOR_REGION` in `data/policies/model_prices.json`.
- UC4, UC5 and UC6 acceptance criteria are proposals approved with the plan, not PRD text.
- 30-day trace retention must be set in the Langfuse project; the code does not enforce it.
- Pillow CVE-2026-137940 has no fix yet. CI ignores that one ID because RiskGuard never uses the affected `ImageMath` feature; recheck in Phase 7.
