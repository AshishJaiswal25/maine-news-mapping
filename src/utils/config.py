"""Typed application settings, loaded from the environment and ``.env``.

Every setting is read exactly once, here. Modules import the module-level
``settings`` singleton rather than touching ``os.environ`` directly, so the set
of knobs this project has is greppable in one file.
"""

from __future__ import annotations

import json
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

# Maine. Scopes every Census and TIGER request.
MAINE_STATE_FIPS = "23"


class Effort(StrEnum):
    """Claude reasoning-effort levels, in increasing order of spend."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


class Settings(BaseSettings):
    """Runtime configuration.

    Field names map to ``MNEM_``-prefixed environment variables, except
    ``anthropic_api_key``, which keeps the SDK's conventional name so the same
    variable serves langchain-anthropic and any ad-hoc script.
    """

    model_config = SettingsConfigDict(
        env_prefix="MNEM_",
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # --- Anthropic -----------------------------------------------------------
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    llm_model: str = "claude-opus-5"
    llm_model_cheap: str = "claude-haiku-4-5"
    llm_effort: Effort = Effort.HIGH
    llm_max_tokens: int = Field(default=16_000, ge=1024, le=128_000)

    # --- Database ------------------------------------------------------------
    database_url: str = "postgresql+psycopg://mnem:mnem@localhost:5433/mnem"

    # --- Census --------------------------------------------------------------
    census_api_key: str = ""
    acs_year: int = Field(default=2022, ge=2009)
    tiger_year: int = Field(default=2023, ge=2010)

    # --- ArcGIS Enterprise ---------------------------------------------------
    # No default: a misconfigured run must fail loudly rather than quietly
    # write into somebody else's portal.
    arcgis_portal_url: str = ""
    arcgis_username: str = ""
    arcgis_password: str = ""
    arcgis_folder: str = "maine-news-ecosystem"
    # Hosted feature service names must be unique within the org.
    arcgis_service_prefix: str = "mnem"
    # Enterprise MCP catalog endpoint, typically https://<host>/server/platform/mcp.
    # Kept separate from arcgis_portal_url rather than derived: the portal and
    # server components are not reliably on the same host or path prefix.
    arcgis_mcp_url: str = ""
    # Only disable for a self-signed dev deployment, never in production.
    arcgis_verify_ssl: bool = True

    # --- Runtime -------------------------------------------------------------
    env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = False
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)

    # --- Collection guardrails ----------------------------------------------
    run_cost_ceiling_usd: float = Field(default=5.0, gt=0)
    min_auto_promote_confidence: float = Field(default=0.80, ge=0.0, le=1.0)
    contact_email: str = ""

    # --- Additional MCP servers the agent may consume ------------------------
    mcp_servers: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @field_validator("mcp_servers", mode="before")
    @classmethod
    def _parse_mcp_servers(cls, value: Any) -> Any:
        """Accept a JSON string from the environment as well as a real dict."""
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return {}
            try:
                return json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"MNEM_MCP_SERVERS must be a JSON object, got {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _check_cross_field_rules(self) -> Settings:
        """Cross-field checks.

        Deliberately a model validator rather than field validators: a field
        validator only sees fields declared *before* it, so
        ``arcgis_verify_ssl`` could not see ``env`` and the production TLS guard
        silently never fired. Model validators see every field regardless of
        declaration order.
        """
        # Boundaries change. Joining current ACS estimates onto older TIGER
        # geography silently drops or misattributes towns that were reorganized
        # in between, surfacing much later as an unexplained population gap.
        if self.tiger_year < self.acs_year:
            raise ValueError(
                f"tiger_year ({self.tiger_year}) is older than acs_year "
                f"({self.acs_year}); demographics would be joined onto stale boundaries"
            )

        if not self.arcgis_verify_ssl and self.env == "production":
            raise ValueError("arcgis_verify_ssl cannot be disabled when env=production")

        return self

    @cached_property
    def libpq_database_url(self) -> str:
        """``database_url`` without SQLAlchemy's driver suffix.

        LangGraph's ``PostgresSaver`` and psycopg's own helpers take a plain
        libpq URL and reject the ``postgresql+psycopg://`` dialect form.
        """
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    @cached_property
    def user_agent(self) -> str:
        """Identify ourselves when fetching third-party sites.

        Local newsrooms are small operations. Anonymous crawling of their sites
        is both discourteous and a fast route to being blocked.
        """
        contact = self.contact_email or "contact-unset"
        return f"MaineNewsEcosystemMap/{self.env} (+{contact})"

    @cached_property
    def is_production(self) -> bool:
        return self.env == "production"

    def require_anthropic_key(self) -> str:
        """Return the Anthropic key, failing loudly if unset.

        langchain-anthropic reads the environment only; unlike the raw SDK it
        does not fall back to an ``ant auth login`` profile, so an unset key is
        fatal rather than merely a different credential source.
        """
        if not self.anthropic_api_key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. langchain-anthropic reads it from the "
                "environment and does not use `ant auth login` profiles. "
                "Copy .env.example to .env and fill it in."
            )
        return self.anthropic_api_key

    def require_arcgis(self) -> tuple[str, str, str]:
        """Return (portal_url, username, password) or fail loudly."""
        missing = [
            name
            for name, value in (
                ("MNEM_ARCGIS_PORTAL_URL", self.arcgis_portal_url),
                ("MNEM_ARCGIS_USERNAME", self.arcgis_username),
                ("MNEM_ARCGIS_PASSWORD", self.arcgis_password),
            )
            if not value
        ]
        if missing:
            raise RuntimeError("ArcGIS Enterprise is not configured; missing " + ", ".join(missing))
        return self.arcgis_portal_url, self.arcgis_username, self.arcgis_password

    def require_arcgis_mcp_url(self) -> str:
        """Return the Enterprise MCP catalog URL or fail loudly."""
        if not self.arcgis_mcp_url:
            raise RuntimeError(
                "MNEM_ARCGIS_MCP_URL is not set. It is normally "
                "https://<enterprise-host>/server/platform/mcp - see the README."
            )
        return self.arcgis_mcp_url


settings = Settings()
