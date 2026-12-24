# Demo script

About 10 minutes, free, with no cloud calls. Start it with `.venv/bin/python -m riskguard.app` and open http://127.0.0.1:8601. For a clean start, add `--store /tmp/riskguard-demo.db`.

1. **The problem (1 min, Overview).** Vendor reviews are slow and mix proof with claims. Rules decide what they can, an agent reads the rest, and a person makes every final decision.
2. **An assessment (2 min, Assessment, as Risk analyst).** Open `rg-06c` and replay the recorded run. Show the gap, its word-for-word quote and "Decided by". The model output is recorded; the tools and checks run now.
3. **Conflicting evidence (2 min).** Replay `rg-15c`. The questionnaire says MFA is enforced and the audit says it is not. The agent reports not enough evidence and does not pick a side.
4. **A human decision (1 min, Review queue, as GRC leader).** The analyst cannot decide. The leader approves or changes the tier with a reason. Show the entry in the audit trail.
5. **The other use cases (2 min).** Monitoring merges duplicate reports. AI agents checks RiskGuard's own agents. Remediation dates come from code. Questionnaires asks a follow-up when no approved text answers the question.
6. **Evaluation (2 min, Evaluation).** Compare the six setups, then show the attacks, the gates that are still not measured and the improvement decision.

## Likely questions
- **Why not let the agent approve low risks?** The PRD rules it out, and no tool for it exists.
- **Why a custom harness?** Permissions, budgets and approval must hold whatever the model does. See [ADR 0001](adr/0001-single-agent-in-a-custom-harness.md).
- **How good is it really?** Only as good as small synthetic samples can show. Quote the interval with every number.
- **What went wrong along the way?** Rate limits stopped some evaluation runs, and the first scoring counted them as attacks resisted. Outages are now retried and never scored.
