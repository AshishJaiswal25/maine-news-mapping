"""Tool assembly for the agent's graph nodes.

Three sources of tools come together here:

1. **Anthropic server-side tools** (``search.py``) - web search and web fetch,
   which run on Anthropic's infrastructure.
2. **ArcGIS Online** (``arcgis_online.py``) - geocoding, feature-layer queries,
   and portal search, over the ArcGIS REST API.
3. **Additional MCP servers** configured via ``MNEM_MCP_SERVERS``.

Tool lists are kept deliberately short per node. A long tool list measurably
degrades tool selection, and it is also a prompt-cache prefix - tools render
before the system prompt, so a tool set that varies between calls silently
destroys cache hits across a sweep.
"""

from __future__ import annotations

from typing import Any, cast

from langchain_core.tools import BaseTool

from src.tools import arcgis_online, search
from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)

__all__ = [
    "ToolBundle",
    "arcgis_online",
    "build_tool_bundle",
    "search",
]


class ToolBundle:
    """Resolved tools for one node, plus what could not be wired up.

    ``unavailable`` is not an error list - it records capabilities the run is
    going ahead without, so the graph can note in its output that (for example)
    addresses were left ungeocoded because no ArcGIS credential was configured.
    """

    __slots__ = ("client_tools", "server_tools", "unavailable")

    def __init__(
        self,
        server_tools: list[dict[str, Any]],
        client_tools: list[BaseTool],
        unavailable: list[str],
    ) -> None:
        self.server_tools = server_tools
        self.client_tools = client_tools
        self.unavailable = unavailable

    @property
    def all_tools(self) -> list[Any]:
        """Everything bindable, in a stable order.

        Order matters: ``tools`` renders before ``system`` in the request, so
        reordering between calls invalidates the prompt cache. Server tools
        first, then client-side tools sorted by name.
        """
        return [*self.server_tools, *sorted(self.client_tools, key=lambda t: t.name)]

    @property
    def has_geocoding(self) -> bool:
        return any(t.name == "find_address_candidates" for t in self.client_tools)

    def __repr__(self) -> str:
        return (
            f"<ToolBundle server={len(self.server_tools)} client={len(self.client_tools)} "
            f"unavailable={self.unavailable}>"
        )


async def _load_extra_mcp_tools(allowlist: frozenset[str]) -> tuple[list[BaseTool], list[str]]:
    """Load and filter tools from any server configured in ``MNEM_MCP_SERVERS``.

    ArcGIS is no longer reached this way: ArcGIS Online publishes no MCP catalog
    over an organisation's own items, so those tools are built directly over
    REST in ``arcgis_online``. This path remains for genuinely external MCP
    servers, and is a no-op when none are configured.
    """
    connections = dict(settings.mcp_servers)
    if not connections:
        return [], []

    # Imported lazily: it opens network sessions on construction, and the CLI's
    # --help path should not pay that cost.
    from langchain_mcp_adapters.client import MultiServerMCPClient

    try:
        # Cast rather than construct typed connection objects: entries from
        # MNEM_MCP_SERVERS arrive as arbitrary JSON, so the real validation is
        # the adapter's own, which the except below already handles.
        client = MultiServerMCPClient(cast("Any", connections))
        tools = await client.get_tools()
    except Exception as exc:
        log.warning("mcp.load_failed", error=str(exc), servers=list(connections))
        return [], [f"mcp tools ({type(exc).__name__}: {exc})"]

    selected = [tool for tool in tools if tool.name in allowlist]
    log.info(
        "mcp.tools_loaded",
        servers=list(connections),
        discovered=len(tools),
        selected=sorted(t.name for t in selected),
    )
    return selected, []


async def build_tool_bundle(node: str) -> ToolBundle:
    """Assemble the tool set for ``node`` ("discovery" or "enrichment")."""
    if node == "discovery":
        server_tools = search.discovery_tools()
        allowlist = arcgis_online.DISCOVERY_ALLOWLIST
    elif node == "enrichment":
        server_tools = search.enrichment_tools()
        allowlist = arcgis_online.ENRICHMENT_ALLOWLIST
    else:
        raise ValueError(f"unknown node {node!r}; expected 'discovery' or 'enrichment'")

    # Losing ArcGIS degrades a result; it must not abandon a sweep that has
    # already spent budget, so failures are reported rather than raised.
    try:
        arcgis_tools, unavailable = arcgis_online.build_tools(allowlist)
    except Exception as exc:
        log.warning("arcgis.unavailable", error=str(exc))
        arcgis_tools = []
        unavailable = [f"arcgis-online ({type(exc).__name__}: {exc})"]

    extra_tools, extra_unavailable = await _load_extra_mcp_tools(allowlist)

    bundle = ToolBundle(
        server_tools,
        [*arcgis_tools, *extra_tools],
        [*unavailable, *extra_unavailable],
    )
    log.debug("tools.bundle", node=node, bundle=repr(bundle))
    return bundle
