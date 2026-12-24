"""Application configuration, loaded from environment variables or the git-ignored `.env`.

Key names match the connectivity scripts in `scripts/`. Secrets are `SecretStr`, so they never
appear in reprs, logs or serialized output. Offline code runs with `Settings(_env_file=None)`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[1]

# Approved total for paid inference. Settings may lower it, never raise it.
APPROVED_SPEND_CAP_USD = 10.0

LIVE_REQUIRED_KEYS: tuple[str, ...] = (
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_SMALL_MODEL",
    "AZURE_OPENAI_LARGE_MODEL",
    "AZURE_OPENAI_EMBEDDING_MODEL",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore",
        case_sensitive=False, hide_input_in_errors=True,
    )  # fmt: skip

    environment: Literal["development", "test", "staging", "production"] = Field(
        default="development", validation_alias="RG_ENVIRONMENT"
    )

    azure_openai_endpoint: str | None = None
    azure_openai_api_key: SecretStr | None = None
    azure_openai_small_model: str | None = None
    azure_openai_large_model: str | None = None
    azure_openai_embedding_model: str | None = None

    # Foundry project for Agent Service. Derived from the model endpoint when unset.
    foundry_project_endpoint: str | None = None
    foundry_project_name: str = "riskguard-ai"

    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str | None = Field(
        default=None, validation_alias=AliasChoices("LANGFUSE_BASE_URL", "LANGFUSE_HOST")
    )

    spend_cap_usd: float = Field(
        default=APPROVED_SPEND_CAP_USD, gt=0, le=APPROVED_SPEND_CAP_USD,
        validation_alias="RG_SPEND_CAP_USD",
    )  # fmt: skip
    spend_ledger_path: Path = Field(
        default=REPO_ROOT / "data/private/spend.db", validation_alias="RG_SPEND_LEDGER_PATH"
    )

    def project_endpoint(self) -> str:
        if self.foundry_project_endpoint:
            return self.foundry_project_endpoint
        host = urlparse(self.azure_openai_endpoint or "").hostname
        if not host:
            raise RuntimeError("no Foundry project endpoint is configured")
        resource = host.split(".")[0]
        return f"https://{resource}.services.ai.azure.com/api/projects/{self.foundry_project_name}"

    def missing_live_keys(self) -> list[str]:
        """Names (never values) of settings needed for live calls that are unset."""
        return [key for key in LIVE_REQUIRED_KEYS if not getattr(self, key.lower())]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
