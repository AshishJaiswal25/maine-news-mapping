"""Tool assembly for the agent's graph nodes.

Three sources of tools come together here:

1. **Anthropic server-side tools** (``search.py``) - web search and web fetch,
   which run on Anthropic's infrastructure.
2. **ArcGIS Enterprise MCP catalog** (``arcgis_mcp.py``) - geocoding and
   feature-layer queries, consumed over MCP rather than reimplemented.
3. **Additional MCP servers** configured via ``MNEM_MCP_SERVERS``.

Tool lists are kept deliberately short per node. A long tool list measurably
degrades tool selection, and it is also a prompt-cache prefix - tools render
before the system prompt, so a tool set that varies between calls silently
destroys cache hits across a sweep.
"""

from __future__ import annotations

from typing import Any, cast

from langchain_core.tools import BaseTool

from src.tools import arcgis_mcp, search
from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)

__all__ = [
    "ToolBundle",
    "arcgis_mcp",
    "build_tool_bundle",
    "search",
]


class ToolBundle:
    """Resolved tools for one node, plus what could not be wired up.

    ``unavailable`` is not an error list - it records capabilities the run is
    going ahead without, so the graph can note in its output that (for example)
    municipalities were left unresolved because Enterprise was unreachable.
    """

    __slots__ = ("mcp_tools", "server_tools", "unavailable")

    def __init__(
        self,
        server_tools: list[dict[str, Any]],
        mcp_tools: list[BaseTool],
        unavailable: list[str],
    ) -> None:
        self.server_tools = server_tools
        self.mcp_tools = mcp_tools
        self.unavailable = unavailable

    @property
    def all_tools(self) -> list[Any]:
        """Everything bindable, in a stable order.

        Order matters: ``tools`` renders before ``system`` in the request, so
        reordering between calls invalidates the prompt cache. Server tools
        first, then MCP tools sorted by name.
        """
        return [*self.server_tools, *sorted(self.mcp_tools, key=lambda t: t.name)]

    @property
    def has_geocoding(self) -> bool:
        return any(t.name == "find_address_candidates" for t in self.mcp_tools)

    def __repr__(self) -> str:
        return (
            f"<ToolBundle server={len(self.server_tools)} mcp={len(self.mcp_tools)} "
            f"unavailable={self.unavailable}>"
        )


async def _load_mcp_tools(allowlist: frozenset[str]) -> tuple[list[BaseTool], list[str]]:
    """Load and filter tools from every configured MCP server.

    Returns (tools, unavailable_reasons). A server that cannot be reached is
    reported rather than raised: losing geocoding degrades the result, but it
    should not abandon a discovery sweep that has already spent budget.
    """
    connections: dict[str, dict[str, Any]] = {}
    unavailable: list[str] = []

    if arcgis_mcp.is_configured():
        try:
            connections["arcgis"] = arcgis_mcp.mcp_connection()
        except Exception as exc:
            log.warning("mcp.arcgis_unavailable", error=str(exc))
            unavailable.append(f"arcgis-enterprise ({type(exc).__name__}: {exc})")
    else:
        unavailable.append("arcgis-enterprise (MNEM_ARCGIS_MCP_URL / MNEM_ARCGIS_PORTAL_URL unset)")

    connections.update(settings.mcp_servers)

    if not connections:
        return [], unavailable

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
        unavailable.append(f"mcp tools ({type(exc).__name__}: {exc})")
        return [], unavailable

    selected = [tool for tool in tools if tool.name in allowlist]
    discovered = {tool.name for tool in tools}

    missing = arcgis_mcp.EXPECTED_TOOLS - discovered
    if missing and "arcgis" in connections:
        # Worth surfacing: it usually means an older Enterprise build or a
        # catalog with a restricted tool set, not a bug on our side.
        log.warning("mcp.arcgis_tools_missing", missing=sorted(missing))

    log.info(
        "mcp.tools_loaded",
        servers=list(connections),
        discovered=len(discovered),
        selected=sorted(t.name for t in selected),
    )
    return selected, unavailable


async def build_tool_bundle(node: str) -> ToolBundle:
    """Assemble the tool set for ``node`` ("discovery" or "enrichment")."""
    if node == "discovery":
        server_tools = search.discovery_tools()
        allowlist = arcgis_mcp.DISCOVERY_ALLOWLIST
    elif node == "enrichment":
        server_tools = search.enrichment_tools()
        allowlist = arcgis_mcp.ENRICHMENT_ALLOWLIST
    else:
        raise ValueError(f"unknown node {node!r}; expected 'discovery' or 'enrichment'")

    mcp_tools, unavailable = await _load_mcp_tools(allowlist)
    bundle = ToolBundle(server_tools, mcp_tools, unavailable)
    log.debug("tools.bundle", node=node, bundle=repr(bundle))
    return bundle
