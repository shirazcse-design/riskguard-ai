# Deployment

## Now: one computer
`python -m riskguard.app`, or `docker compose up --build` for the same free demo in a container. Both serve http://127.0.0.1:8601 on this computer only. The container holds no credentials and makes no cloud calls. Its data is lost when it is removed.

## Proposal: Azure Container Apps
Nothing below is built or provisioned. Each step needs the owner's approval because it creates paid resources.

| Need | Proposal | Why |
|---|---|---|
| Hosting | One Container App each for the API and the dashboard; only the dashboard is public | Keeps the API private |
| Sign-in | Microsoft Entra ID, with roles mapped to the four personas | Demo sign-in lets anyone pick any role |
| Model access | Managed identity for Foundry | No keys to store or rotate |
| Other secrets | Key Vault for the Langfuse keys | Never in the image or app settings |
| Data | Azure Database for PostgreSQL | SQLite allows one writer and lives on local disk |
| Retrieval | Keep the local index; move to Azure AI Search only if the corpus outgrows it | It has 43 policy passages today |
| Audit | Copy each audit hash to immutable Blob Storage | The log shows tampering but cannot prevent it |
| Spend | Keep the ledger, move it to PostgreSQL, and add an Azure budget alert | The ledger is a local file today |

**Before real vendor data:** real sign-in, access reviews, a data protection review, evaluation on real labeled cases, model quota sized for the load, alerts with an on-call owner, and a tested restore.

**Order:** registry and environment, identity and Key Vault, database, private API, dashboard, then alerts. Roll back by sending traffic to the previous Container Apps revision. An agent change rolls back separately with `python -m riskguard.improve.proposals`.
