# Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Foundation: config, schemas, providers, tracing, guardrails, CI | Done |
| 2 | Synthetic data, rules, ML, UC2 scoring | Done |
| 3 | RAG and MCP tools | Built; NIST source awaiting owner confirmation |
| 4 | UC1 assessment end to end, approval core, app shell | Built; first human decision on a live run is the owner's |
| 5 | UC3–UC7 and dashboard pages | Built; UC4 shows NIST text once the owner confirms the source |
| 6a | Analyze: live runs and open-coding by a person | Runs and labeling page ready; notes are the owner's |
| 6b | Measure: judges, experiments, adversarial suite | Not started |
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

## Foundry agents
| Use case | Foundry agent | Status |
|---|---|---|
| UC1 | `riskguard-uc1-vendor-assessor` | Published; see `data/agents/published.json` |
| UC5 | `riskguard-uc5-remediation-planner` | Published |
| UC6 | `riskguard-uc6-questionnaire-assistant` | Published |

The others have no agent on purpose. UC2 is rules and ML. UC3 uses rules for triggers and a model only to flag unusual weeks. UC4 checks facts in a manifest. UC7 is a human decision, and PRD §5 rules out autonomous risk acceptance.

## Locked test exposure log
- 2026-12-23: during Phase 2, UC2 rules and ML output for one locked case (`rg-05b`) was displayed, and early checks compared rules with all 60 labels. Nothing was tuned from it and no agent has run on these cases. Since then `load_cases()` excludes the locked split unless asked. The release report must repeat this note.

## Open items
- `risk-policy-v2` was approved by the owner on 2026-12-23. It adds points for incidents and open findings. The owner agreed with the 14 sampled tiers under v1; v2 left those tiers unchanged but raised three other open cases (`rg-10a`, `rg-15a`, `rg-15c`) that no person has checked.
- NIST AI RMF text is staged but not searchable until the owner confirms it with `python -m riskguard.rag.corpus --confirm-nist "NAME"`. It adds 72 passages, so rerun the retrieval benchmark and recheck the cutoff afterwards.
- LLM reranking gave cleaner results and better refusals than vector search alone, but is slower and paid. It is a candidate for the Phase 7 improvement cycle.
- Bounded agentic retrieval is deferred to Phase 6 and is first on the cut list.
- Model prices are `UNVERIFIED_FOR_REGION` in `data/policies/model_prices.json`.
- UC4, UC5 and UC6 acceptance criteria are proposals approved with the plan, not PRD text.
- Policy documents list more control requirements than `risk_policy.json` scores (two per control). The document now says so; decide whether to score more of them.
- UC1 agent v2 is overcautious on a clean vendor written as prose: on `rg-01c` it answered `INSUFFICIENT_EVIDENCE` in 2 of 3 repeat runs on 2026-12-23 (expected `CONTROL_EFFECTIVE`). Candidate for the Phase 7 improvement cycle; do not tune it before Phase 6 measures it.
- The UC4 tier scale and the UC5 owner directory are proposals in `usecases/agent_governance/service.py` and `data/policies/treatment_policy.json`.
- UC4 rates RiskGuard's own agents High, because held-out evaluation and Langfuse retention are not evidenced yet. Phases 6 and 7 should close both.
- UC3 runs on demand or from a scheduler with `python -m riskguard.usecases.monitoring.service`; no schedule is set up. Closure evidence in the app is synthetic samples.
- UC5 and UC6 were first tested on two development scenarios each. That is a smoke test, not a quality measure.
- Phase 6a found that a vendor with no documents at all could not be sent for review (`rg-11a`), because the draft had nothing to cite. Fixed in code on 2026-12-24; the failed run stays in the sample.
- Persona sign-in is for local demos: anyone on this computer can pick any role.
- The injection warning is a pattern match and misses unfamiliar wording. It is a reviewer hint only.
- 30-day trace retention must be set in the Langfuse project; the code does not enforce it.
- Pillow CVE-2026-137940 has no fix yet. CI ignores that one ID because RiskGuard never uses the affected `ImageMath` feature; recheck in Phase 7.
