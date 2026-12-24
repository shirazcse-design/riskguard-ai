## 1 Agent register
Every AI agent has a manifest that lists its purpose, owner, model, tools, data access and version. An agent without a named owner may not run in production.
## 2 Permissions
Agents receive the least privilege they need. Agents may read and prepare drafts. An agent may not approve, pay, delete, send externally or change permissions. Tool access is granted by an allowlist and is denied by default.
## 3 Evaluation evidence
Before release an agent is tested on a held-out set, including adversarial cases. Results are recorded with sample sizes. Evaluation evidence older than 6 months, or produced for a different version, is treated as missing. Missing evaluation evidence is never counted as a pass.
## 4 Tracing
Every agent run is traced with its version, tool calls, cost and outcome. Traces contain no secrets and no unrestricted personal data. Traces are kept for 30 days.
## 5 Guardrails
Agents have limits on steps, tool calls, time and cost. Content from documents and tools is treated as data and cannot give the agent instructions. Failures stop safely and are handed to a person.
## 6 Human oversight
A person approves any agent output that changes a risk decision. Reviewers can override the agent and must record why.
