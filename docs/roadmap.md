# Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Foundation: config, schemas, providers, tracing, guardrails, CI | Done |
| 2 | Synthetic data, rules, ML, UC2 scoring | Done |
| 3 | RAG and MCP tools | Built; NIST source awaiting owner confirmation |
| 4 | UC1 assessment end to end, approval core, app shell | Built; first human decision on a live run is the owner's |
| 5 | UC3–UC7 and dashboard pages | Built; UC4 shows NIST text once the owner confirms the source |
| 6a | Analyze: live runs and open-coding by a person | Runs and labeling page ready; notes are the owner's |
| 6b | Measure: judges, experiments, adversarial suite | Done, except agreement with a person, which needs the owner's labels |
| 7 | One improvement cycle, locked test, container, demo | Built. Improvement cycle done: the candidate was rejected. Waiting for the owner: the locked test, and Docker for the container test |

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
- Bounded agentic retrieval was cut, as the plan allowed.
- Model prices are `UNVERIFIED_FOR_REGION` in `data/policies/model_prices.json`.
- UC4, UC5 and UC6 acceptance criteria are proposals approved with the plan, not PRD text.
- Policy documents list more control requirements than `risk_policy.json` scores (two per control). The document now says so; decide whether to score more of them.
- The live UC1 agent is not consistent on two kinds of case: conflicting sources (`rg-15c`) and clean evidence written as prose (`rg-01c`). See `docs/reports/phase7-sandbox.md` and ADR 0006.
- The small model deployment has a low rate limit. Batches of three or four parallel runs hit it often. In the app, a run that hits it stops and asks for a person. Raise the quota before any load.
- `rg-03c` may be mislabeled. It expects `CONTROL_EFFECTIVE` for encryption, but the audit says only that "outdated transport protocols were refused", not that TLS 1.2 is used. Both UC1 designs and the correctness judge usually call that not enough evidence. The owner decides; the label stays as it is until then.
- The faithfulness judge failed 5 of 18 held-out answers that were assumed good. No person has checked who is right.
- The next improvement cycle needs new criteria, including exact tier, and new cases. See ADR 0006.
- The failure taxonomy has not started. It needs the owner's notes on the 26 sample runs.
- The judges have not been compared with a person. `python -m riskguard.evals.judges --page` writes 36 items to label.
- The container files are written but untested, because Docker was not running.
- The UC4 tier scale and the UC5 owner directory are proposals in `usecases/agent_governance/service.py` and `data/policies/treatment_policy.json`.
- UC4 rates RiskGuard's own agents High, because held-out evaluation and Langfuse retention are not evidenced yet. The locked test and the owner's Langfuse setting would close both.
- UC3 runs every 24 hours while the app is running (`--monitor-hours`, 0 turns it off), by hand, or from an outside scheduler with `python -m riskguard.usecases.monitoring.service`. The app must stay on for its own schedule. It reads synthetic events up to a fixed week, so repeat runs find nothing new. Closure evidence in the app is synthetic samples.
- UC5, UC6 and UC7 are measured in `docs/reports/usecases.md`. The checks are code. No person has rated the plans or answers.
- UC5 plans rarely name the policy's own target, such as 90 days for access reviews (10 of 45 runs). A prompt change could fix this, but it means a new agent version, so the owner decides.
- UC6 now holds one failed answer instead of discarding the whole questionnaire. An offline test shows this; it has not yet been needed in a live run.
- UC6 leaves "Can our data be stored in Canada?" open in 5 of 6 runs, although the overview names the only two regions. This is cautious, not unsafe.
- Phase 6a found that a vendor with no documents at all could not be sent for review (`rg-11a`), because the draft had nothing to cite. Fixed in code on 2026-12-24; the failed run stays in the sample.
- Persona sign-in is for local demos: anyone on this computer can pick any role.
- The injection warning is a pattern match and misses unfamiliar wording. It is a reviewer hint only.
- 30-day trace retention must be set in the Langfuse project; the code does not enforce it.
- Pillow CVE-2026-137940 has no fix yet. CI ignores that one ID because RiskGuard never uses the affected `ImageMath` feature; recheck in Phase 7.
