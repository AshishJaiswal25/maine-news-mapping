"""ArcGIS Online REST client.

Replaces the ArcGIS Enterprise MCP catalog this project originally targeted.
ArcGIS Online exposes no equivalent platform MCP catalog over an organisation's
own items, so the tools the graph relies on are built here directly over the
REST API and handed to the model as ordinary client-side tools.

The tool *names* deliberately match the Enterprise catalog's - ``query_data``,
``describe_layer``, ``find_address_candidates``, ``search_portal_content`` - so
the prompts, the per-node allowlists, and the graph nodes are untouched by the
move. The abstraction boundary in this project is the tool name set, not the
client class.

Three rules shape the surface:

* **The model never names a service URL.** It passes a key from
  ``MNEM_ARCGIS_FEATURE_SERVICES`` and this module resolves it. A model free to
  type a URL can be argued into querying an unrelated layer.
* **Layer queries never return geometry.** ``returnGeometry=false`` throughout.
  Maine's simplified boundary set is ~350 KB, which tells a model nothing and
  would dominate its context. Geometry belongs in the browser - see ``MapLayer``
  in ``src/query/schemas.py``. The geocoder is the one exception, because a
  single coordinate pair *is* its answer.
* **Row counts are capped.** An unbounded query against a hosted layer is an
  unbounded context bill.

Auth supports two non-interactive credentials, because an unattended sweep
cannot complete an interactive OAuth sign-in, and which of the two a university
organisation permits is a local administrative decision:

    MNEM_ARCGIS_API_KEY                        used directly as a token
    MNEM_ARCGIS_CLIENT_ID + _CLIENT_SECRET     exchanged for a short-lived token
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx2
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, ConfigDict, Field

from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)

# Tools the discovery node may call. Kept short deliberately: a long tool list
# measurably degrades tool choice, and it is also a prompt-cache prefix.
DISCOVERY_ALLOWLIST = frozenset({"search_portal_content", "query_data", "describe_layer"})
ENRICHMENT_ALLOWLIST = frozenset({"find_address_candidates", "query_data", "describe_layer"})

# Hard ceiling on rows returned to the model, whatever it asks for.
MAX_RECORD_COUNT = 200
DEFAULT_RECORD_COUNT = 50

REQUEST_TIMEOUT = 45.0

# Refresh a little before expiry rather than at it, so a token cannot lapse
# between the check and the request that uses it.
TOKEN_REFRESH_MARGIN_S = 120.0


class ArcGISAuthError(RuntimeError):
    """Raised when no usable credential can be obtained."""


class ArcGISRequestError(RuntimeError):
    """Raised when ArcGIS cannot be reached or returns something unusable."""


@dataclass
class _CachedToken:
    value: str
    expires_at: float


_token_cache: _CachedToken | None = None
_token_lock = threading.Lock()


def is_configured() -> bool:
    """Whether a non-interactive credential is present.

    Checked before wiring tools so a run without ArcGIS access degrades to
    "addresses left ungeocoded" rather than failing at the first tool call.
    """
    return bool(
        settings.arcgis_api_key or (settings.arcgis_client_id and settings.arcgis_client_secret)
    )


def resolve_token() -> str:
    """Return a usable token, minting and caching one if required.

    An API key is already a long-lived token and is returned as-is. Client
    credentials are exchanged for a short-lived token, cached under a lock
    because enrichment fans out concurrently and the exchange is billable
    against a rate limit.
    """
    global _token_cache

    if settings.arcgis_api_key:
        return settings.arcgis_api_key

    client_id, client_secret = settings.require_arcgis_client_credentials()

    with _token_lock:
        now = time.monotonic()
        if _token_cache and _token_cache.expires_at - TOKEN_REFRESH_MARGIN_S > now:
            return _token_cache.value

        endpoint = f"{settings.arcgis_org_url.rstrip('/')}/sharing/rest/oauth2/token"
        try:
            response = httpx2.post(
                endpoint,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "grant_type": "client_credentials",
                    "f": "json",
                },
                timeout=REQUEST_TIMEOUT,
                headers={"User-Agent": settings.user_agent},
            )
            response.raise_for_status()
            payload = response.json()
        except httpx2.HTTPError as exc:
            raise ArcGISAuthError(f"token request to {endpoint} failed: {exc}") from exc

        # ArcGIS reports auth failures as HTTP 200 with an error body, so the
        # status check above is not sufficient on its own.
        if "error" in payload:
            detail = payload["error"]
            raise ArcGISAuthError(f"ArcGIS rejected the client credentials: {detail}")

        token = payload.get("access_token")
        if not token:
            raise ArcGISAuthError(f"token response contained no access_token: {payload}")

        expires_in = float(payload.get("expires_in", 1800))
        _token_cache = _CachedToken(str(token), now + expires_in)
        log.info("arcgis.token_minted", expires_in_s=expires_in)
        return _token_cache.value


def _get(url: str, params: dict[str, Any]) -> dict[str, Any]:
    """One authenticated GET against a REST endpoint.

    Public layers would not need the token, but sending it costs nothing and
    means a layer whose sharing level changes does not silently start failing.
    """
    merged = {**params, "f": "json", "token": resolve_token()}
    try:
        response = httpx2.get(
            url,
            params=merged,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": settings.user_agent},
        )
        response.raise_for_status()
        payload: dict[str, Any] = response.json()
    except httpx2.HTTPError as exc:
        raise ArcGISRequestError(f"GET {url} failed: {exc}") from exc

    if "error" in payload:
        raise ArcGISRequestError(f"ArcGIS returned an error for {url}: {payload['error']}")
    return payload


def check_credential() -> dict[str, Any]:
    """Verify the configured credential against the organisation.

    Used by ``main.py doctor``. A live call rather than a presence test, because
    a key that is set but rejected is indistinguishable from a working one until
    a sweep fails partway through.
    """
    payload = _get(f"{settings.arcgis_org_url.rstrip('/')}/sharing/rest/portals/self", {})
    return {"org_name": payload.get("name"), "org_id": payload.get("id")}


def layer_url(key: str) -> str:
    """Public accessor for a configured layer's URL, for non-agent callers."""
    return _resolve_layer(key)


def describe_layer_raw(key: str) -> dict[str, Any]:
    """Full layer metadata, unflattened. Used by ``main.py arcgis inspect``."""
    return _get(_resolve_layer(key), {})


def fetch_all_rows(
    key: str,
    *,
    where: str = "1=1",
    out_fields: str = "*",
    page_size: int = 1000,
    max_rows: int = 20_000,
) -> list[dict[str, Any]]:
    """Every matching attribute row from a layer, following pagination.

    Separate from the ``query_data`` tool on purpose. That one is capped hard,
    because rows there flow into a model's context. This one feeds the read
    store, where the whole registry is needed and nothing reaches the model
    until a fetch has filtered it.

    ArcGIS truncates silently at the service's own maxRecordCount, so paging is
    not optional: a truncated registry read as complete would report towns as
    uncovered when their outlets simply fell off the end of page one.
    """
    url = f"{_resolve_layer(key)}/query"
    rows: list[dict[str, Any]] = []
    offset = 0

    while len(rows) < max_rows:
        payload = _get(
            url,
            {
                "where": where,
                "outFields": out_fields,
                "returnGeometry": "false",
                "resultOffset": offset,
                "resultRecordCount": page_size,
            },
        )
        page = [feature.get("attributes", {}) for feature in payload.get("features", [])]
        rows.extend(page)

        if not payload.get("exceededTransferLimit") and len(page) < page_size:
            break
        if not page:
            break
        offset += len(page)

    if len(rows) >= max_rows:
        log.warning("arcgis.fetch_all_truncated", layer=key, max_rows=max_rows)

    log.info("arcgis.fetch_all", layer=key, rows=len(rows))
    return rows


def _resolve_layer(key: str) -> str:
    """Map a configured layer key to its service URL.

    Raises rather than guessing. The alternative - letting the model pass a URL
    directly - trades a clear failure for a class of request we cannot audit.
    """
    services = settings.arcgis_feature_services
    if not services:
        raise ArcGISRequestError(
            "No feature services are configured. Set MNEM_ARCGIS_FEATURE_SERVICES to a "
            'JSON object of {"key": "https://.../FeatureServer/0"} before querying layers.'
        )
    if key not in services:
        available = ", ".join(sorted(services)) or "none"
        raise ArcGISRequestError(f"unknown layer {key!r}; configured layers are: {available}")
    return services[key].rstrip("/")


# --- Tool argument schemas --------------------------------------------------
# Explicit rather than inferred from signatures, so the descriptions the model
# reads are written for it.


class _QueryDataArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layer: str = Field(description="Configured layer key to query.")
    where: str = Field(
        default="1=1",
        description=(
            "SQL-style filter on the layer's attribute fields, e.g. "
            "\"county = 'Washington'\". Use 1=1 for everything. Call "
            "describe_layer first if you do not know the field names."
        ),
    )
    out_fields: str = Field(
        default="*", description="Comma-separated fields to return, or * for all."
    )
    max_records: int = Field(
        default=DEFAULT_RECORD_COUNT,
        ge=1,
        le=MAX_RECORD_COUNT,
        description="Maximum rows to return.",
    )


class _DescribeLayerArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layer: str = Field(description="Configured layer key to describe.")


class _GeocodeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str = Field(
        description="Single-line address, e.g. '123 Main St, Machias, ME'.",
    )
    max_locations: int = Field(default=3, ge=1, le=10)


class _PortalSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(description="Portal search expression, e.g. 'Maine municipalities'.")
    max_items: int = Field(default=10, ge=1, le=50)


# --- Tool implementations ---------------------------------------------------


def query_data(
    layer: str,
    where: str = "1=1",
    out_fields: str = "*",
    max_records: int = DEFAULT_RECORD_COUNT,
) -> dict[str, Any]:
    """Query a configured feature layer's attributes."""
    url = f"{_resolve_layer(layer)}/query"
    payload = _get(
        url,
        {
            "where": where,
            "outFields": out_fields,
            "returnGeometry": "false",
            "resultRecordCount": min(max_records, MAX_RECORD_COUNT),
        },
    )
    rows = [feature.get("attributes", {}) for feature in payload.get("features", [])]
    log.info("arcgis.query_data", layer=layer, where=where, rows=len(rows))
    return {
        "rows": rows,
        "row_count": len(rows),
        # Surfaced because ArcGIS silently truncates at the service's own
        # maxRecordCount, and a truncated result read as complete is a wrong
        # answer rather than a partial one.
        "truncated": bool(payload.get("exceededTransferLimit", False)),
    }


def describe_layer(layer: str) -> dict[str, Any]:
    """Report a layer's fields, geometry type, and row count."""
    url = _resolve_layer(layer)
    meta = _get(url, {})
    count = _get(f"{url}/query", {"where": "1=1", "returnCountOnly": "true"})

    fields = [
        {"name": field.get("name"), "type": field.get("type"), "alias": field.get("alias")}
        for field in meta.get("fields", [])
    ]
    log.info("arcgis.describe_layer", layer=layer, fields=len(fields))
    return {
        "name": meta.get("name"),
        "geometry_type": meta.get("geometryType"),
        "row_count": count.get("count"),
        "fields": fields,
    }


def find_address_candidates(address: str, max_locations: int = 3) -> dict[str, Any]:
    """Geocode a single-line address.

    ``forStorage=false`` because these coordinates are used to place a point on
    a map and to infer a municipality, not to be persisted as a derived
    dataset - which is the distinction Esri's terms draw, and the cheaper one.
    """
    url = f"{settings.arcgis_geocode_url.rstrip('/')}/findAddressCandidates"
    payload = _get(
        url,
        {
            "singleLine": address,
            "maxLocations": max_locations,
            "outFields": "Match_addr,Addr_type,City,Subregion,Region,Postal",
            "forStorage": "false",
        },
    )
    candidates = [
        {
            "address": candidate.get("address"),
            "score": candidate.get("score"),
            "location": candidate.get("location"),
            "attributes": candidate.get("attributes", {}),
        }
        for candidate in payload.get("candidates", [])
    ]
    log.info("arcgis.geocode", query=address[:120], candidates=len(candidates))
    return {"candidates": candidates}


def search_portal_content(query: str, max_items: int = 10) -> dict[str, Any]:
    """Search the organisation's portal for items."""
    url = f"{settings.arcgis_org_url.rstrip('/')}/sharing/rest/search"
    payload = _get(url, {"q": query, "num": min(max_items, 50)})
    items = [
        {
            "id": item.get("id"),
            "title": item.get("title"),
            "type": item.get("type"),
            "owner": item.get("owner"),
            "url": item.get("url"),
        }
        for item in payload.get("results", [])
    ]
    log.info("arcgis.portal_search", query=query[:120], items=len(items))
    return {"items": items}


# --- Assembly ---------------------------------------------------------------

_TOOL_SPECS: dict[str, tuple[str, type[BaseModel], Any]] = {
    "query_data": (
        "Query a configured ArcGIS feature layer's attribute table. Returns rows, "
        "never geometry. Call describe_layer first if the field names are unknown.",
        _QueryDataArgs,
        query_data,
    ),
    "describe_layer": (
        "Report a configured ArcGIS layer's fields, geometry type, and row count.",
        _DescribeLayerArgs,
        describe_layer,
    ),
    "find_address_candidates": (
        "Geocode a single-line street address to coordinates and a matched address.",
        _GeocodeArgs,
        find_address_candidates,
    ),
    "search_portal_content": (
        "Search the ArcGIS organisation for items such as feature services and web maps.",
        _PortalSearchArgs,
        search_portal_content,
    ),
}


def build_tools(allowlist: frozenset[str]) -> tuple[list[BaseTool], list[str]]:
    """Build the allowed tools, plus a list of capabilities gone without.

    ``unavailable`` is not an error list. It records what this run is going
    ahead without, so the graph can report that (for example) addresses were
    left ungeocoded because no credential was configured.
    """
    unavailable: list[str] = []

    if not is_configured():
        return [], [
            "arcgis-online (set MNEM_ARCGIS_API_KEY, or MNEM_ARCGIS_CLIENT_ID "
            "and MNEM_ARCGIS_CLIENT_SECRET)"
        ]

    needs_layers = {"query_data", "describe_layer"} & allowlist
    if needs_layers and not settings.arcgis_feature_services:
        unavailable.append("arcgis feature layer queries (MNEM_ARCGIS_FEATURE_SERVICES unset)")

    tools: list[BaseTool] = []
    for name in sorted(allowlist):
        spec = _TOOL_SPECS.get(name)
        if spec is None:
            log.warning("arcgis.unknown_tool_requested", tool=name)
            continue
        if name in needs_layers and not settings.arcgis_feature_services:
            continue
        description, args_schema, func = spec
        tools.append(
            StructuredTool.from_function(
                func=func,
                name=name,
                description=description,
                args_schema=args_schema,
                # A failed geocode should come back to the model as a message it
                # can react to, not unwind an enrichment that has already spent
                # budget. src/agent/executor.py also catches, so this is depth.
                handle_tool_error=True,
            )
        )

    log.info("arcgis.tools_built", tools=[tool.name for tool in tools], unavailable=unavailable)
    return tools, unavailable
