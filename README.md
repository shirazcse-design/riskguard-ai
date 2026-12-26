# RiskGuard AI

An agentic enterprise risk management platform: vendor risk assessment, scoring, monitoring, AI agent governance, remediation planning, security questionnaires and risk acceptance. It is an AI Product Manager portfolio project that uses synthetic data only.

**Status: all seven use cases work end to end and have been evaluated on small synthetic samples.** The agents are published in Microsoft Foundry and monitored in Langfuse. The [release report](docs/reports/release.md) lists every gate, including those not measured yet. See [docs/roadmap.md](docs/roadmap.md).

| Use case | Decided by |
|---|---|
| UC1 Vendor risk assessment | Rules, then a Foundry agent for evidence the rules cannot read |
| UC2 Risk scoring | Rules, with an ML tier that can only raise concern |
| UC3 Monitoring | Runs every 24 hours; rules for events, Isolation Forest flags unusual activity |
| UC4 AI agent governance | Rules against a versioned standard, including RiskGuard's own agents |
| UC5 Remediation planning | A Foundry agent drafts; code sets the dates |
| UC6 Security questionnaires | A Foundry agent answers from approved text or asks a follow-up |
| UC7 Risk acceptance | People only; code limits the period and ends it on time |

A person makes every final decision.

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

## Evaluate
```bash
.venv/bin/python -m riskguard.evals.gates --all    # recompute the release gates, free
```
Results, sample sizes and failures are in [docs/reports](docs/reports) and on the app's Evaluation page. The [demo script](docs/demo-script.md) walks through them, and [docs/deployment.md](docs/deployment.md) covers the container and a cloud proposal.

## Design
- Rules decide first, models assist, and humans make every final decision.
- One tool-using agent runs inside a deterministic harness with hard run limits.
- Paid inference has a hard cap enforced in code. Traces are redacted before they leave the machine.

Decisions are recorded in [docs/adr](docs/adr). Some modules are adapted from the author's ComplianceGuard AI project; see [docs/provenance.md](docs/provenance.md).
