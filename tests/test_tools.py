"""Tool declarations, ArcGIS Online wiring, and graceful degradation.

The degradation tests matter most: a sweep that has already spent budget must
not be lost because ArcGIS was unreachable. Losing geocoding should downgrade
the result, not abandon the run.
"""

from __future__ import annotations

import pytest

from src.tools import ToolBundle, arcgis_online, build_tool_bundle, search
from src.utils.config import Settings


class TestServerToolDeclarations:
    def test_uses_current_tool_type_versions(self) -> None:
        """The dated type strings are the API contract, not cosmetic."""
        assert search.web_search_tool()["type"] == "web_search_20260209"
        assert search.web_fetch_tool()["type"] == "web_fetch_20260209"

    def test_recognized_as_builtin_by_langchain_anthropic(self) -> None:
        """If this drifts, bind_tools would treat them as custom tools and the
        request would fail, so pin the behaviour rather than assume it."""
        from langchain_anthropic.chat_models import _is_builtin_tool

        assert _is_builtin_tool(search.web_search_tool())
        assert _is_builtin_tool(search.web_fetch_tool())

    def test_web_fetch_omits_citations(self) -> None:
        """Citations plus output_config.format is a 400 from the API, and every
        extraction call in this project uses output_config.format."""
        assert "citations" not in search.web_fetch_tool()

    def test_search_is_biased_to_maine(self) -> None:
        location = search.web_search_tool()["user_location"]
        assert location["region"] == "Maine"
        assert location["country"] == "US"

    def test_directory_spam_is_blocked(self) -> None:
        blocked = search.web_search_tool()["blocked_domains"]
        assert "yelp.com" in blocked
        assert "yellowpages.com" in blocked

    def test_enrichment_favours_fetch_over_search(self) -> None:
        """Enrichment reads one outlet's own pages; discovery casts a wide net."""
        enrich = {tool["name"]: tool for tool in search.enrichment_tools()}
        discover = {tool["name"]: tool for tool in search.discovery_tools()}
        assert enrich["web_fetch"]["max_uses"] > enrich["web_search"]["max_uses"]
        assert discover["web_search"]["max_uses"] > enrich["web_search"]["max_uses"]

    def test_tool_definitions_are_deterministic(self) -> None:
        """Tools render before the system prompt, so any variation between calls
        destroys the prompt cache across a sweep."""
        assert search.discovery_tools() == search.discovery_tools()


class TestArcGISConfiguration:
    def test_not_configured_without_a_credential(self) -> None:
        assert arcgis_online.is_configured() is False

    def test_api_key_alone_is_sufficient(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An API key is already a token, so no exchange is needed."""
        monkeypatch.setattr(arcgis_online.settings, "arcgis_api_key", "AAPK-test")
        assert arcgis_online.is_configured() is True
        assert arcgis_online.resolve_token() == "AAPK-test"

    def test_client_credentials_alone_are_sufficient(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(arcgis_online.settings, "arcgis_client_id", "id")
        monkeypatch.setattr(arcgis_online.settings, "arcgis_client_secret", "secret")
        assert arcgis_online.is_configured() is True

    def test_half_a_client_credential_pair_is_rejected(self) -> None:
        """Otherwise this surfaces as an opaque auth failure mid-sweep."""
        with pytest.raises(ValueError, match="MNEM_ARCGIS_CLIENT_SECRET"):
            Settings(_env_file=None, arcgis_client_id="id")
        with pytest.raises(ValueError, match="MNEM_ARCGIS_CLIENT_ID"):
            Settings(_env_file=None, arcgis_client_secret="secret")

    def test_credential_error_explains_why_oauth_login_is_unusable(self) -> None:
        settings = Settings(_env_file=None)
        with pytest.raises(RuntimeError, match="unattended"):
            settings.require_arcgis_client_credentials()

    def test_unknown_layer_key_names_the_configured_ones(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The model passes a key, never a URL, so an unknown key must not
        silently fall through to somebody else's service."""
        monkeypatch.setattr(
            arcgis_online.settings,
            "arcgis_feature_services",
            {"outlets": "https://services.test/arcgis/rest/services/Outlets/FeatureServer/0"},
        )
        with pytest.raises(arcgis_online.ArcGISRequestError, match="outlets"):
            arcgis_online._resolve_layer("boundaries")

    def test_layer_query_is_refused_when_none_are_configured(self) -> None:
        with pytest.raises(arcgis_online.ArcGISRequestError, match="MNEM_ARCGIS_FEATURE_SERVICES"):
            arcgis_online._resolve_layer("outlets")

    def test_feature_services_accept_a_json_string(self) -> None:
        settings = Settings(
            _env_file=None,
            arcgis_feature_services='{"outlets": "https://services.test/FeatureServer/0"}',
        )
        assert settings.arcgis_feature_services["outlets"].endswith("/0")

    def test_allowlists_stay_short_and_keep_geocoding_in_enrichment(self) -> None:
        """A short tool list measurably improves tool selection."""
        combined = arcgis_online.DISCOVERY_ALLOWLIST | arcgis_online.ENRICHMENT_ALLOWLIST
        assert "get_map_image" not in combined
        assert "solve_route" not in combined
        assert "find_address_candidates" in arcgis_online.ENRICHMENT_ALLOWLIST
        assert "find_address_candidates" not in arcgis_online.DISCOVERY_ALLOWLIST

    def test_user_agent_identifies_the_project(self) -> None:
        settings = Settings(_env_file=None, contact_email="who@example.edu")
        assert "MaineNewsEcosystemMap" in settings.user_agent
        assert "who@example.edu" in settings.user_agent

    def test_user_agent_flags_a_missing_contact(self) -> None:
        assert "contact-unset" in Settings(_env_file=None).user_agent


class TestArcGISToolConstruction:
    def test_no_tools_without_a_credential(self) -> None:
        tools, unavailable = arcgis_online.build_tools(arcgis_online.ENRICHMENT_ALLOWLIST)
        assert tools == []
        assert any("arcgis-online" in reason for reason in unavailable)

    def test_geocoding_survives_when_no_layers_are_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Layer queries and geocoding fail independently. An org with a key but
        no configured layers can still geocode, which is the only ArcGIS
        capability enrichment actually depends on."""
        monkeypatch.setattr(arcgis_online.settings, "arcgis_api_key", "AAPK-test")
        tools, unavailable = arcgis_online.build_tools(arcgis_online.ENRICHMENT_ALLOWLIST)

        names = {tool.name for tool in tools}
        assert names == {"find_address_candidates"}
        assert any("MNEM_ARCGIS_FEATURE_SERVICES" in reason for reason in unavailable)

    def test_layer_tools_appear_once_services_are_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(arcgis_online.settings, "arcgis_api_key", "AAPK-test")
        monkeypatch.setattr(
            arcgis_online.settings,
            "arcgis_feature_services",
            {"outlets": "https://services.test/FeatureServer/0"},
        )
        tools, unavailable = arcgis_online.build_tools(arcgis_online.DISCOVERY_ALLOWLIST)

        assert {tool.name for tool in tools} == arcgis_online.DISCOVERY_ALLOWLIST
        assert unavailable == []

    def test_record_count_is_capped(self) -> None:
        """An unbounded query against a hosted layer is an unbounded context bill."""
        schema = arcgis_online._QueryDataArgs
        field = schema.model_fields["max_records"]
        assert any(
            getattr(meta, "le", None) == arcgis_online.MAX_RECORD_COUNT for meta in field.metadata
        )


class TestToolBundle:
    def test_stable_ordering_for_cache_stability(self) -> None:
        bundle = ToolBundle(
            server_tools=[search.web_search_tool()], client_tools=[], unavailable=[]
        )
        assert bundle.all_tools == bundle.all_tools

    def test_reports_absent_geocoding(self) -> None:
        bundle = ToolBundle(server_tools=[], client_tools=[], unavailable=["arcgis"])
        assert bundle.has_geocoding is False

    @pytest.mark.asyncio
    async def test_unconfigured_arcgis_degrades_rather_than_raising(self) -> None:
        """A sweep must still run without ArcGIS, reporting what it lost."""
        bundle = await build_tool_bundle("discovery")
        assert bundle.server_tools, "server tools must survive"
        assert bundle.client_tools == []
        assert any("arcgis-online" in reason for reason in bundle.unavailable)

    @pytest.mark.asyncio
    async def test_rejects_unknown_node_name(self) -> None:
        with pytest.raises(ValueError, match="unknown node"):
            await build_tool_bundle("nonsense")


class TestSettingsValidation:
    def test_tiger_year_must_not_predate_acs_year(self) -> None:
        """Joining current estimates onto stale boundaries silently drops towns."""
        with pytest.raises(ValueError, match="stale boundaries"):
            Settings(_env_file=None, acs_year=2022, tiger_year=2019)

    def test_mcp_servers_accepts_a_json_string(self) -> None:
        settings = Settings(
            _env_file=None,
            mcp_servers='{"x": {"url": "https://x.test/mcp", "transport": "streamable_http"}}',
        )
        assert settings.mcp_servers["x"]["transport"] == "streamable_http"

    def test_mcp_servers_rejects_malformed_json(self) -> None:
        with pytest.raises(ValueError, match="must be a JSON object"):
            Settings(_env_file=None, mcp_servers="{not json")

    def test_libpq_url_strips_the_sqlalchemy_driver(self) -> None:
        """PostgresSaver rejects the postgresql+psycopg:// dialect form."""
        settings = Settings(_env_file=None, database_url="postgresql+psycopg://u:p@host:5433/db")
        assert settings.libpq_database_url == "postgresql://u:p@host:5433/db"

    def test_missing_anthropic_key_explains_the_profile_caveat(self) -> None:
        settings = Settings(_env_file=None, anthropic_api_key="")
        with pytest.raises(RuntimeError, match="ant auth login"):
            settings.require_anthropic_key()
