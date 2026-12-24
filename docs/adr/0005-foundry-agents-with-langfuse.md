# ADR-0005: Agents in Foundry, control in RiskGuard, monitoring in Langfuse

**Status:** Accepted, 2026-12-23. Extends ADR-0001 and ADR-0003.

**Decision.** Each agent is a versioned prompt agent in Microsoft Foundry Agent Service: instructions, model, tool definitions and output schema. RiskGuard runs the loop and executes every tool call. Langfuse is the system of record for traces, scores and dashboards.

**Why.**
- Agents are visible and versioned in Foundry, where a governance team would look for them.
- Tool execution, tenant scope, run caps, the spend cap and human approval stay in our code, where they are tested.
- The agent gets read tools only. RiskGuard saves the draft after its checks pass, so unverified output never reaches a reviewer as a draft.

**Controls.** Definitions live in this repo. Each run pins a published version whose hash matches the repo, and a test fails when a change has not been published. Conversations are sent with `store=False`.

**Trade-offs.** Agent Service needs an Entra ID sign-in (`az login`) as well as the API key used for embeddings. Runs started from the Foundry playground bypass our tools, spend cap and Langfuse traces, so they are for inspection only. The Langfuse dashboard API is marked unstable.
