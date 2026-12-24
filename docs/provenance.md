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

Everything else under `riskguard/` is new.
