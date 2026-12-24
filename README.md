# RiskGuard AI

An agentic enterprise risk management platform: vendor risk assessment, scoring, monitoring, AI agent governance, remediation planning, security questionnaires and risk acceptance. It is an AI Product Manager portfolio project that uses synthetic data only.

**Status: early build.** Risk scoring (UC2) and the vendor assessment agent (UC1) work end to end, with a dashboard, human review and an audit trail. The other use cases are not built yet. The agent is published in Microsoft Foundry and monitored in Langfuse. Baselines on synthetic data are in [docs/reports](docs/reports). See [docs/roadmap.md](docs/roadmap.md).

## Setup
```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -c requirements/constraints.txt -e ".[ml,mcp,agents,app,dev]"
[ -f .env ] || cp .env.example .env    # then fill in your own values
.venv/bin/pytest -q -m "not live"
```

## Run the demo
```bash
.venv/bin/python -m riskguard.app    # then open http://127.0.0.1:8601
```
This replays recorded agent runs: no cost and no cloud calls. The tools, checks and approvals run for real. Assess a case as the risk analyst, then switch to the GRC leader to decide it. `--live` also allows paid runs of the Foundry agent; it needs `.env` and `az login`.

## Design
- Rules decide first, models assist, and humans make every final decision.
- One tool-using agent runs inside a deterministic harness with hard run limits.
- Paid inference has a hard cap enforced in code. Traces are redacted before they leave the machine.

Decisions are recorded in [docs/adr](docs/adr). Some modules are adapted from the author's ComplianceGuard AI project; see [docs/provenance.md](docs/provenance.md).
