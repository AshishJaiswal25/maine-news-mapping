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

from pydantic import Field, ValidationInfo, field_validator, model_validator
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
    # Reasoning: the Ask tab and the collection agent.
    llm_model: str = "claude-opus-5-5"
    llm_model_cheap: str = "claude-haiku-4-5"
    llm_effort: Effort = Effort.HIGH
    llm_max_tokens: int = Field(default=16_000, ge=1024, le=128_000)

    # --- Database ------------------------------------------------------------
    database_url: str = "postgresql+psycopg://mnem:mnem@localhost:5433/mnem"

    # --- Media Cloud ---------------------------------------------------------
    # Open news archive, administered by a consortium including Northeastern.
    # Free key from https://search.mediacloud.org/.
    mediacloud_api_key: str = ""
    # "Maine, United States - State & Local". Every query is scoped to this, so
    # a national paper mentioning a Maine town cannot enter a result.
    mediacloud_collection_id: int = 38381370
    # Media Cloud withholds article text from unprivileged keys (403 on
    # `expanded`). Flip this once researcher text access is granted: ingest then
    # stores Media Cloud's own text and the URL fetcher skips those stories.
    mediacloud_text_access: bool = False

    # --- News pipeline -------------------------------------------------------
    # The headline/article pipeline behind the news map. Separate from the
    # outlet registry: these rows describe what was published, not who exists.
    # Days of news the database keeps. Each update adds the newest days and,
    # once the window is full, drops the oldest, so it rolls forward a day at
    # a time. 90, because the desert map needs about three months before a
    # small town's monthly select board meeting reliably shows up in it.
    news_window_days: int = Field(default=90, ge=1, le=90)
    # Tagging each story with places and topics: a narrow, high-volume task.
    news_geotag_model: str = "claude-sonnet-5-5"
    news_geotag_effort: Effort = Effort.MEDIUM
    # Spend cap per calendar month (UTC), across geotag and topic batches.
    # Checked against each batch's worst case before it is sent, so a run
    # stops before the cap rather than after it.
    news_geotag_cost_ceiling_usd: float = Field(default=60.0, gt=0)
    # Article fetching. One request per domain at a time, with a pause, because
    # these are small newsrooms' servers and we are a research crawler.
    news_fetch_concurrency: int = Field(default=8, ge=1, le=32)
    news_fetch_domain_delay_s: float = Field(default=1.0, ge=0.0)
    news_fetch_timeout_s: float = Field(default=20.0, gt=0)
    # Where the news database lives. Unset means data/news/news.db; a deploy
    # points this at its text-free snapshot.
    news_db_path: Path | None = None

    # --- Public question limits ----------------------------------------------
    # A deployed /ask can be called by anyone and every call is billed. Off by
    # default locally; set both on a public deploy.
    ask_enabled: bool = True
    ask_daily_budget_usd: float | None = Field(default=None, gt=0)
    ask_rate_limit_per_hour: int = Field(default=0, ge=0)
    # Finished answers kept for repeat questions on the same data. A hit costs
    # nothing and skips the limits above. 0 entries turns the cache off.
    ask_answer_cache_size: int = Field(default=128, ge=0)
    # Also bounds how long a reviewed change in the registry can take to show
    # when the registry is read from ArcGIS, whose edits this process cannot see.
    ask_answer_cache_ttl_s: float = Field(default=6 * 3600, gt=0)

    # --- Census --------------------------------------------------------------
    census_api_key: str = ""
    acs_year: int = Field(default=2022, ge=2009)
    tiger_year: int = Field(default=2023, ge=2010)

    # --- ArcGIS Online -------------------------------------------------------
    arcgis_org_url: str = "https://www.arcgis.com"
    # Two non-interactive credentials, either of which is sufficient. An
    # unattended sweep cannot complete an interactive OAuth sign-in, and which
    # of these an institutional organisation permits is a local decision.
    arcgis_api_key: str = ""
    arcgis_client_id: str = ""
    arcgis_client_secret: str = ""
    # Layer key -> feature service URL, including the layer index. The model
    # passes a key from this map and never a URL of its own composition.
    arcgis_feature_services: dict[str, str] = Field(default_factory=dict)
    arcgis_geocode_url: str = "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer"

    # Where the read side gets outlets from. "jsonl" reads what our own agent
    # collected; "arcgis" reads layers someone else maintains.
    read_source: Literal["jsonl", "arcgis"] = "jsonl"

    # Maps our field names onto the layer's column names, e.g.
    # {"name": "OUTLET_NAME", "municipality_geoid": "GEOID"}. Config rather than
    # code because the schema of a layer we do not own is not ours to assume,
    # and it will differ between the layers we read.
    arcgis_field_map: dict[str, str] = Field(default_factory=dict)

    # What the outlet layer claims to cover, as free text, e.g.
    # "Washington and Hancock counties". Declared rather than inferred: a layer
    # holding one row for a county does not mean that county was surveyed, and
    # guessing would let the map report a gap in someone's data as a finding
    # about Maine. Left unset, answers report that coverage is unknown.
    arcgis_coverage_scope: str = ""

    arcgis_folder: str = "maine-news-ecosystem"
    # Hosted feature service names must be unique within the org.
    arcgis_service_prefix: str = "mnem"

    # --- Runtime -------------------------------------------------------------
    env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = False
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    # Origins the browser may call the API from. Defaults to the Vite dev
    # server; a deployed frontend must be added explicitly rather than by
    # widening this to "*", which would let any page issue billable questions.
    api_cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    # Optional pattern for origins too numerous to list, such as a Vercel
    # project's per-branch preview URLs. Anchor it: an unanchored pattern
    # would admit any site whose name merely contains the project's.
    api_cors_origin_regex: str | None = None
    # A built frontend (`npm run build` output) to serve from this API, so one
    # service hosts the site and its data on one origin and needs no CORS.
    # Unset in development, where Vite serves the frontend itself.
    frontend_dist: Path | None = None

    # --- Collection guardrails ----------------------------------------------
    run_cost_ceiling_usd: float = Field(default=5.0, gt=0)
    min_auto_promote_confidence: float = Field(default=0.80, ge=0.0, le=1.0)
    contact_email: str = ""

    # --- Additional MCP servers the agent may consume ------------------------
    mcp_servers: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @field_validator(
        "anthropic_api_key",
        "mediacloud_api_key",
        "census_api_key",
        "arcgis_api_key",
        "arcgis_client_secret",
        mode="before",
    )
    @classmethod
    def _trim_credential(cls, value: Any) -> Any:
        """Drop whitespace and wrapping quotes pasted along with a key.

        A key pasted into a hosting dashboard often carries a trailing space or
        newline. Sent as a header, that is illegal, and the SDK reports it as a
        bare "Connection error" that points everywhere but the key.
        """
        if isinstance(value, str):
            return value.strip().strip('"').strip("'").strip()
        return value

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

    @field_validator("arcgis_feature_services", "arcgis_field_map", mode="before")
    @classmethod
    def _parse_json_mapping(cls, value: Any, info: ValidationInfo) -> Any:
        """Accept a JSON string from the environment as well as a real dict."""
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return {}
            try:
                return json.loads(stripped)
            except json.JSONDecodeError as exc:
                variable = f"MNEM_{(info.field_name or '').upper()}"
                raise ValueError(f"{variable} must be a JSON object, got {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _check_cross_field_rules(self) -> Settings:
        """Cross-field checks.

        Deliberately a model validator rather than field validators: a field
        validator only sees fields declared *before* it, so a rule spanning two
        fields silently never fires when they are declared in the wrong order.
        Model validators see every field regardless of declaration order.
        """
        # Boundaries change. Joining current ACS estimates onto older TIGER
        # geography silently drops or misattributes towns that were reorganized
        # in between, surfacing much later as an unexplained population gap.
        if self.tiger_year < self.acs_year:
            raise ValueError(
                f"tiger_year ({self.tiger_year}) is older than acs_year "
                f"({self.acs_year}); demographics would be joined onto stale boundaries"
            )

        # Half a client-credential pair is always a configuration mistake, and
        # it would otherwise surface as an opaque ArcGIS auth rejection much
        # later, inside a sweep that has already spent budget.
        if bool(self.arcgis_client_id) != bool(self.arcgis_client_secret):
            missing = (
                "MNEM_ARCGIS_CLIENT_SECRET" if self.arcgis_client_id else "MNEM_ARCGIS_CLIENT_ID"
            )
            raise ValueError(f"ArcGIS client credentials are incomplete; {missing} is unset")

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

    def require_arcgis_client_credentials(self) -> tuple[str, str]:
        """Return (client_id, client_secret) or fail loudly.

        Only reached when no API key is set, since an API key is already a
        token and needs no exchange.
        """
        if not (self.arcgis_client_id and self.arcgis_client_secret):
            raise RuntimeError(
                "ArcGIS Online is not configured. Set MNEM_ARCGIS_API_KEY, or both "
                "MNEM_ARCGIS_CLIENT_ID and MNEM_ARCGIS_CLIENT_SECRET. An interactive "
                "OAuth sign-in is not usable here because sweeps run unattended."
            )
        return self.arcgis_client_id, self.arcgis_client_secret


settings = Settings()
