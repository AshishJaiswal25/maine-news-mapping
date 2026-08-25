"""Tool declarations, ArcGIS Enterprise wiring, and graceful degradation.

The degradation tests matter most: a sweep that has already spent budget must
not be lost because a portal was unreachable. Losing geocoding should downgrade
the result, not abandon the run.
"""

from __future__ import annotations

import pytest

from src.tools import ToolBundle, arcgis_mcp, build_tool_bundle, search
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
    def test_not_configured_when_urls_are_absent(self) -> None:
        assert arcgis_mcp.is_configured() is False

    def test_require_arcgis_names_every_missing_variable(self) -> None:
        settings = Settings(_env_file=None, arcgis_portal_url="https://portal.test/portal")
        with pytest.raises(RuntimeError) as excinfo:
            settings.require_arcgis()
        message = str(excinfo.value)
        assert "MNEM_ARCGIS_USERNAME" in message
        assert "MNEM_ARCGIS_PASSWORD" in message
        assert "MNEM_ARCGIS_PORTAL_URL" not in message

    def test_mcp_url_error_explains_the_expected_shape(self) -> None:
        settings = Settings(_env_file=None)
        with pytest.raises(RuntimeError, match="server/platform/mcp"):
            settings.require_arcgis_mcp_url()

    def test_connection_uses_streamable_http_and_carries_token_twice(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The token rides in the query string (what Esri documents) and as a
        bearer header, so a proxy that strips one still leaves the other."""
        monkeypatch.setattr(
            arcgis_mcp.settings, "arcgis_mcp_url", "https://portal.test/server/platform/mcp"
        )
        connection = arcgis_mcp.mcp_connection(token="TOK123")

        assert connection["transport"] == "streamable_http"
        assert "token=TOK123" in connection["url"]
        assert connection["headers"]["Authorization"] == "Bearer TOK123"

    def test_connection_appends_token_to_existing_query(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(arcgis_mcp.settings, "arcgis_mcp_url", "https://portal.test/mcp?v=2")
        url = arcgis_mcp.mcp_connection(token="T")["url"]
        assert url.endswith("?v=2&token=T")

    def test_allowlists_exclude_irrelevant_catalog_tools(self) -> None:
        """A short tool list measurably improves tool selection."""
        combined = arcgis_mcp.DISCOVERY_ALLOWLIST | arcgis_mcp.ENRICHMENT_ALLOWLIST
        assert "get_map_image" not in combined
        assert "solve_route" not in combined
        assert "find_address_candidates" in arcgis_mcp.ENRICHMENT_ALLOWLIST

    def test_user_agent_identifies_the_project(self) -> None:
        settings = Settings(_env_file=None, contact_email="who@example.edu")
        assert "MaineNewsEcosystemMap" in settings.user_agent
        assert "who@example.edu" in settings.user_agent

    def test_user_agent_flags_a_missing_contact(self) -> None:
        assert "contact-unset" in Settings(_env_file=None).user_agent


class TestToolBundle:
    def test_stable_ordering_for_cache_stability(self) -> None:
        bundle = ToolBundle(server_tools=[search.web_search_tool()], mcp_tools=[], unavailable=[])
        assert bundle.all_tools == bundle.all_tools

    def test_reports_absent_geocoding(self) -> None:
        bundle = ToolBundle(server_tools=[], mcp_tools=[], unavailable=["arcgis"])
        assert bundle.has_geocoding is False

    @pytest.mark.asyncio
    async def test_unconfigured_enterprise_degrades_rather_than_raising(self) -> None:
        """A sweep must still run without a portal, reporting what it lost."""
        bundle = await build_tool_bundle("discovery")
        assert bundle.server_tools, "server tools must survive"
        assert bundle.mcp_tools == []
        assert any("arcgis-enterprise" in reason for reason in bundle.unavailable)

    @pytest.mark.asyncio
    async def test_rejects_unknown_node_name(self) -> None:
        with pytest.raises(ValueError, match="unknown node"):
            await build_tool_bundle("nonsense")


class TestSettingsValidation:
    def test_tiger_year_must_not_predate_acs_year(self) -> None:
        """Joining current estimates onto stale boundaries silently drops towns."""
        with pytest.raises(ValueError, match="stale boundaries"):
            Settings(_env_file=None, acs_year=2022, tiger_year=2019)

    def test_insecure_tls_is_refused_in_production(self) -> None:
        with pytest.raises(ValueError, match="arcgis_verify_ssl"):
            Settings(_env_file=None, env="production", arcgis_verify_ssl=False)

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
