"""ArcGIS Enterprise MCP catalog client.

ArcGIS Enterprise exposes a platform-wide MCP catalog, so the geospatial tools
this project needs already exist and do not have to be reimplemented. The
catalog covers, among others:

    query_data                query published feature layers
    find_address_candidates   geocode an address
    reverse_geocode           point to address
    describe_layer            layer schema and extent
    get_map_image             rendered map image
    solve_route               network routing

Consuming these means the agent geocodes newsroom addresses and resolves towns
to municipal boundaries through Esri's own services rather than through a
geocoder we would otherwise have to build and maintain.

Auth is a generated ArcGIS Enterprise token. Tokens are short-lived, so one is
minted per session rather than cached to disk.
"""

from __future__ import annotations

from typing import Any

import httpx2

from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)

# Tool names we expect from the catalog. Used to warn when a deployment does
# not expose what the graph relies on, instead of failing later with a
# confusing "unknown tool" error mid-run.
EXPECTED_TOOLS = frozenset(
    {
        "query_data",
        "find_address_candidates",
        "reverse_geocode",
        "describe_layer",
        "search_portal_content",
    }
)

# Tools the agent is allowed to call. get_map_image returns an image the agent
# cannot act on, and solve_route is irrelevant to Layer A; excluding them keeps
# the tool list short, which measurably improves tool-choice accuracy.
DISCOVERY_ALLOWLIST = frozenset({"search_portal_content", "query_data", "describe_layer"})
ENRICHMENT_ALLOWLIST = frozenset({"find_address_candidates", "query_data", "describe_layer"})


class ArcGISAuthError(RuntimeError):
    """Raised when an Enterprise token cannot be obtained."""


def generate_token(*, expiration_minutes: int = 60) -> str:
    """Mint an ArcGIS Enterprise token via the portal's generateToken endpoint.

    ``client=referer`` with an explicit referer is the form Enterprise expects
    for a programmatic client; the referer must match what is sent on later
    requests or the token is rejected as invalid.
    """
    portal_url, username, password = settings.require_arcgis()
    endpoint = f"{portal_url.rstrip('/')}/sharing/rest/generateToken"

    try:
        response = httpx2.post(
            endpoint,
            data={
                "username": username,
                "password": password,
                "client": "referer",
                "referer": portal_url,
                "expiration": str(expiration_minutes),
                "f": "json",
            },
            timeout=30.0,
            verify=settings.arcgis_verify_ssl,
            headers={"User-Agent": settings.user_agent},
        )
        response.raise_for_status()
        payload = response.json()
    except httpx2.HTTPError as exc:
        raise ArcGISAuthError(f"generateToken request to {endpoint} failed: {exc}") from exc

    # Enterprise reports auth failures as HTTP 200 with an error body, so the
    # status check above is not sufficient on its own.
    if "error" in payload:
        detail = payload["error"].get("message", payload["error"])
        raise ArcGISAuthError(f"generateToken rejected the credentials: {detail}")

    token = payload.get("token")
    if not token:
        raise ArcGISAuthError(f"generateToken returned no token: {payload}")

    log.info("arcgis.token_minted", portal=portal_url, expires_in_min=expiration_minutes)
    return str(token)


def mcp_connection(token: str | None = None) -> dict[str, Any]:
    """Build the ``MultiServerMCPClient`` connection entry for the catalog.

    The token goes in the query string because that is the mechanism Esri
    documents for this endpoint. It is also sent as a bearer header, which
    deployments behind a reverse proxy that strips query strings will use
    instead; whichever the server honours, one of them arrives.
    """
    mcp_url = settings.require_arcgis_mcp_url()
    resolved = token or generate_token()
    separator = "&" if "?" in mcp_url else "?"

    return {
        "transport": "streamable_http",
        "url": f"{mcp_url}{separator}token={resolved}",
        "headers": {
            "Authorization": f"Bearer {resolved}",
            "User-Agent": settings.user_agent,
        },
        # Enterprise geoprocessing can be slow; the default read timeout is too
        # short for a query against a large feature layer.
        "timeout": 60.0,
        "sse_read_timeout": 300.0,
    }


def is_configured() -> bool:
    """Whether Enterprise MCP is configured well enough to attempt a connection.

    Checked before wiring tools so a run without Enterprise access degrades to
    "town names left unresolved" rather than crashing at the first tool call.
    """
    return bool(settings.arcgis_mcp_url and settings.arcgis_portal_url)
