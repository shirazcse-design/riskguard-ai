"""Publish agents to Microsoft Foundry Agent Service and run them. Runs are PAID.

    .venv/bin/python -m riskguard.agents.foundry             # compare the repo with Foundry
    .venv/bin/python -m riskguard.agents.foundry --publish   # create versions that changed

Agent Service needs an Entra ID sign-in (`az login`), not the API key. Each run pins one
published version whose definition hash matches this repo, so an edit made in the Foundry portal
cannot silently change what runs.
"""

from __future__ import annotations

import argparse
import json
import time
from typing import Any

from riskguard.agents.specs import EXPERIMENTS, SPECS, AgentSpec, definition_hash
from riskguard.config import REPO_ROOT, Settings, get_settings
from riskguard.providers.base import ModelRequest, ModelTurn, ToolCallRequest
from riskguard.providers.foundry import _chat_usage, _PaidCaller
from riskguard.providers.pricing import ModelTier, TokenUsage
from riskguard.providers.spend import SpendLedger
from riskguard.schemas.common import StrictModel

REGISTRY = REPO_ROOT / "data/agents/published.json"


class PublishedAgent(StrictModel):
    name: str
    version: str
    model: str
    prompt_version: str
    definition_sha256: str


class AgentNotPublished(RuntimeError):
    pass


def project_client(settings: Settings) -> Any:
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential

    return AIProjectClient(
        endpoint=settings.project_endpoint(),
        credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
    )


def deployment_for(settings: Settings, tier: ModelTier) -> str:
    name = {
        ModelTier.SMALL: settings.azure_openai_small_model,
        ModelTier.LARGE: settings.azure_openai_large_model,
    }.get(tier)
    if not name:
        raise RuntimeError(f"no chat deployment configured for tier {tier}")
    return name


def load_registry() -> dict[str, PublishedAgent]:
    if not REGISTRY.exists():
        return {}
    return {k: PublishedAgent(**v) for k, v in json.loads(REGISTRY.read_text()).items()}


def published(spec: AgentSpec, deployment: str) -> PublishedAgent:
    """The version to run. Fails when the repo definition was changed but not published."""
    entry = load_registry().get(spec.name)
    if entry is None or entry.definition_sha256 != definition_hash(spec.definition(deployment)):
        raise AgentNotPublished(f"{spec.name}: run `python -m riskguard.agents.foundry --publish`")
    return entry


def publish(client: Any, spec: AgentSpec, deployment: str) -> PublishedAgent:
    definition = spec.definition(deployment)
    created = client.agents.create_version(
        agent_name=spec.name,
        body={
            "definition": definition,
            "description": spec.description,
            "metadata": {
                "use_case": spec.use_case,
                "prompt_version": spec.prompt_version,
                "definition_sha256": definition_hash(definition),
            },
        },
    )
    entry = PublishedAgent(
        name=spec.name,
        version=str(created.version),
        model=deployment,
        prompt_version=spec.prompt_version,
        definition_sha256=definition_hash(definition),
    )
    registry = {**load_registry(), spec.name: entry}
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY.write_text(
        json.dumps({k: v.model_dump() for k, v in sorted(registry.items())}, indent=1) + "\n"
    )
    return entry


class FoundryAgent(_PaidCaller):
    """A published agent as a `ChatModel`: the definition lives in Foundry, the loop lives here."""

    def __init__(
        self, spec: AgentSpec, entry: PublishedAgent, client: Any, ledger: SpendLedger, **kw: Any
    ) -> None:
        super().__init__(client, ledger, **kw)
        self.spec, self.entry = spec, entry
        self.name, self.tier = entry.model, spec.tier
        self._definition = json.dumps(spec.definition(entry.model), ensure_ascii=False)

    @classmethod
    def from_settings(cls, settings: Settings, spec: AgentSpec) -> FoundryAgent:
        entry = published(spec, deployment_for(settings, spec.tier))
        client = project_client(settings).get_openai_client(max_retries=0, timeout=60.0)
        return cls(spec, entry, client, SpendLedger.from_settings(settings))

    def worst_case(self, request: ModelRequest) -> TokenUsage:
        """Upper bound: the published definition and the conversation, one token per byte."""
        size = len(self._definition.encode()) + len(
            json.dumps(request.input_items, ensure_ascii=False).encode()
        )
        return TokenUsage(input_tokens=size, output_tokens=request.max_output_tokens)

    def complete(self, request: ModelRequest) -> ModelTurn:
        started = time.perf_counter()
        response, usage, cost = self._paid(
            self.tier,
            request.purpose,
            self.worst_case(request),
            lambda: self._client.responses.create(
                input=request.input_items,
                max_output_tokens=request.max_output_tokens,
                store=False,
                include=["reasoning.encrypted_content"],
                extra_body={
                    "agent_reference": {
                        "type": "agent_reference",
                        "name": self.entry.name,
                        "version": self.entry.version,
                    }
                },
            ),
            _chat_usage,
        )
        return ModelTurn(
            text=response.output_text or None,
            tool_calls=[
                ToolCallRequest(call_id=i.call_id, name=i.name, arguments=i.arguments)
                for i in response.output
                if i.type == "function_call"
            ],
            output_items=[i.model_dump(exclude_none=True) for i in response.output],
            usage=usage,
            latency_ms=(time.perf_counter() - started) * 1000,
            cost_usd=cost,
            truncated=response.status == "incomplete",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    client = project_client(settings)
    in_foundry = {a.name for a in client.agents.list()}
    for spec in [*SPECS.values(), *EXPERIMENTS.values()]:
        deployment = deployment_for(settings, spec.tier)
        try:
            entry = published(spec, deployment)
            client.agents.get_version(agent_name=entry.name, agent_version=entry.version)
            print(f"{spec.name}: version {entry.version} is published and matches the repo")
        except AgentNotPublished:
            state = "changed" if spec.name in in_foundry else "not in Foundry yet"
            if args.publish:
                entry = publish(client, spec, deployment)
                print(f"{spec.name}: published version {entry.version} on {deployment}")
            else:
                print(f"{spec.name}: {state}. Add --publish to create a version.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
