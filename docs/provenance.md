# Provenance

Adapted from the author's ComplianceGuard AI repository at commit `63ef757`. No data, reports or metrics were copied.

| RiskGuard file | Origin | Change |
|---|---|---|
| `observability/audit.py`, `guardrails/budgets.py`, `schemas/common.py` | Same path | Renamed only |
| `observability/redaction.py` | Same path | Personal-data patterns, content references |
| `observability/tracing.py` | Same path | Second mask layer, error capture, outage isolation, cost fields |
| `guardrails/authorization.py` | Same path | Risk roles, actions and tools; argument schema registry |
| `guardrails/approval.py`, `schemas/review.py` | Same path | Generic subjects and outcomes; input checked before audit |
| `schemas/agent_state.py` | Same path | RiskGuard workflow phases |
| `evals/metrics.py` | Same path | Renamed only |
| `rag/corpus.py`, `rag/retrieval.py`, `rag/embeddings.py` | `rag/{corpus,retrievers,grounding,embeddings}.py` | Rewritten for policy documents; same tenant-filter, fusion and hash-cache ideas |
| `harness/runner.py` | `agents/harness.py` | Same idea of a capped loop; written new for Foundry agents |
| `mcp/server.py`, `mcp/tools.py` | `mcp/{server,session,tools}.py` | Server structure reused; the eight risk tools and transactional audit are new |
| `improve/proposals.py`, `evals/{gates,release,judges}.py` | `improve/{proposals,models}.py`, `evals/{gates,release,judges}.py` | Same ideas (human-only decisions, hash-chained log, separate gates, one locked run); written new |

Everything else under `riskguard/` is new.

## External source
NIST AI 100-1 (AI RMF 1.0) from https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf. The PDF hash, page numbers and confirmation status are in `data/corpus/nist_ai_rmf.json`. Only the 72 subcategory statements were extracted; line-break hyphens were rejoined by script.
