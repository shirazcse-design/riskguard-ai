# RiskGuard AI

An agentic enterprise risk management platform: vendor risk assessment, scoring, monitoring, AI agent governance, remediation planning, security questionnaires and risk acceptance. It is an AI Product Manager portfolio project that uses synthetic data only.

**Status: early build.** Risk scoring (UC2) and the vendor assessment agent (UC1) work from code; there is no user interface yet. The agent is published in Microsoft Foundry and monitored in Langfuse. Baselines on synthetic data are in [docs/reports](docs/reports). See [docs/roadmap.md](docs/roadmap.md).

## Setup
```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -c requirements/constraints.txt -e ".[ml,mcp,agents,app,dev]"
[ -f .env ] || cp .env.example .env    # then fill in your own values
.venv/bin/pytest -q -m "not live"
```

## Design
- Rules decide first, models assist, and humans make every final decision.
- One tool-using agent runs inside a deterministic harness with hard run limits.
- Paid inference has a hard cap enforced in code. Traces are redacted before they leave the machine.

Decisions are recorded in [docs/adr](docs/adr). Some modules are adapted from the author's ComplianceGuard AI project; see [docs/provenance.md](docs/provenance.md).
