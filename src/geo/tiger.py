"""Census TIGERweb client for Maine's county subdivisions.

Fully deterministic: no language model is involved anywhere in this module.
That is the point. The municipal boundary set is the foundation every published
number rests on, so it comes from the Census Bureau directly and is
re-runnable, byte-comparable, and auditable.

Layer resolution is discovered from service metadata rather than hardcoded.
TIGERweb publishes the current vintage as top-level layers and older vintages
as group layers named "ACS 2025", "Census 2020", and so on. Those ids shift
when a new vintage is published, so pinning an integer would silently start
returning a different year's boundaries.
"""

from __future__ import annotations

from typing import Any

import httpx2

from src.geo.schemas import County, CountyGeometry, MunicipalGeometry, Municipality, classify
from src.utils.config import MAINE_STATE_FIPS, settings
from src.utils.logger import get_logger

log = get_logger(__name__)

SERVICE_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb"
    "/Places_CouSub_ConCity_SubMCD/MapServer"
)

SUBDIVISION_LAYER_NAME = "County Subdivisions"

# Counties live in a different service. Kept separate rather than derived by
# dissolving the 529 subdivisions: a union of simplified polygons leaves slivers
# and seams along shared edges, and the Census already publishes the authoritative
# county boundary.
COUNTY_SERVICE_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer"
)
COUNTY_LAYER_NAME = "Counties"

COUNTY_ATTRIBUTE_FIELDS = (
    "GEOID",
    "NAME",
    "BASENAME",
    "AREALAND",
    "AREAWATER",
    "INTPTLAT",
    "INTPTLON",
)

# Attribute fields we actually use. Requesting "*" would also pull a dozen
# CBSA/NECTA codes that mean nothing for a municipality-level analysis.
ATTRIBUTE_FIELDS = (
    "GEOID",
    "NAME",
    "BASENAME",
    "COUNTY",
    "COUSUBCC",
    "LSADC",
    "AREALAND",
    "AREAWATER",
    "INTPTLAT",
    "INTPTLON",
)

# Douglas-Peucker tolerance in degrees, applied server-side. At 0.001 the whole
# state is ~350 KB instead of 7 MB, and all 529 subdivisions survive with
# non-null geometry - verified, because over-simplifying silently drops the
# island subdivisions (Louds Island, Marshall Island) that matter most to a
# coverage map.
DEFAULT_SIMPLIFY_OFFSET = 0.001

# TIGERweb caps a single response. Well above Maine's 529, but a future vintage
# or a wider scope could exceed it, and a silently truncated boundary set is
# indistinguishable from towns that do not exist.
PAGE_SIZE = 1000

REQUEST_TIMEOUT = 60.0


class TigerError(RuntimeError):
    """Raised when TIGERweb cannot be queried or returns something unusable."""


def _client() -> httpx2.Client:
    """An HTTP client that identifies the project.

    The Census Bureau permits anonymous access, but attributing our traffic is
    the same courtesy applied to the newsrooms whose sites we fetch.
    """
    return httpx2.Client(
        timeout=REQUEST_TIMEOUT,
        headers={"User-Agent": settings.user_agent},
        follow_redirects=True,
    )


def _get_json(client: httpx2.Client, url: str, params: dict[str, Any]) -> dict[str, Any]:
    """GET ``url`` and parse JSON, converting ArcGIS's in-band errors.

    An ArcGIS REST endpoint reports failure as HTTP 200 with an ``error`` key,
    so checking the status code alone is not enough.
    """
    try:
        response = client.get(url, params=params)
        response.raise_for_status()
    except httpx2.HTTPError as exc:
        raise TigerError(f"TIGERweb request failed: {exc}") from exc

    try:
        payload: dict[str, Any] = response.json()
    except ValueError as exc:
        raise TigerError(f"TIGERweb returned non-JSON content from {url}") from exc

    if "error" in payload:
        detail = payload["error"]
        raise TigerError(f"TIGERweb error: {detail.get('message', detail)}")
    return payload


def resolve_layer_id(vintage: int | None = None, *, client: httpx2.Client | None = None) -> int:
    """Find the County Subdivisions layer id for ``vintage``.

    ``vintage=None`` selects the current top-level layer, which is what an
    ingestion should normally use. Passing a year selects the matching group
    layer, and an unavailable year raises with the list of what is published
    rather than quietly falling back to a different year's boundaries.
    """
    owns_client = client is None
    active = client or _client()
    try:
        meta = _get_json(active, SERVICE_URL, {"f": "json"})
        layers = meta.get("layers", [])

        if vintage is None:
            for layer in layers:
                if layer.get("parentLayerId") == -1 and layer.get("name") == SUBDIVISION_LAYER_NAME:
                    layer_id = int(layer["id"])
                    log.info("tiger.layer_resolved", vintage="current", layer_id=layer_id)
                    return layer_id
            raise TigerError(f"no top-level {SUBDIVISION_LAYER_NAME!r} layer in {SERVICE_URL}")

        groups = {
            layer["name"]: layer
            for layer in layers
            if layer.get("subLayerIds") and layer.get("parentLayerId") == -1
        }
        matching = [name for name in groups if name.endswith(str(vintage))]
        if not matching:
            available = ", ".join(sorted(groups)) or "none"
            raise TigerError(
                f"TIGERweb publishes no vintage matching {vintage}. Available: {available}. "
                "Omit the vintage to use the current boundaries."
            )

        group = groups[matching[0]]
        by_id = {int(layer["id"]): layer for layer in layers}
        for child_id in group["subLayerIds"]:
            child = by_id.get(int(child_id))
            if child is not None and child.get("name") == SUBDIVISION_LAYER_NAME:
                log.info("tiger.layer_resolved", vintage=matching[0], layer_id=int(child_id))
                return int(child_id)
        raise TigerError(f"vintage {matching[0]!r} has no {SUBDIVISION_LAYER_NAME!r} sublayer")
    finally:
        if owns_client:
            active.close()


def _paged_query(
    client: httpx2.Client, layer_id: int, params: dict[str, Any], collection_key: str
) -> list[dict[str, Any]]:
    """Run a query, following ``exceededTransferLimit`` to completion.

    Maine fits in one page today. This exists so that a larger scope, or a
    vintage with a smaller server cap, returns a short set loudly rather than a
    truncated one silently.
    """
    url = f"{SERVICE_URL}/{layer_id}/query"
    collected: list[dict[str, Any]] = []
    offset = 0

    while True:
        page_params = {**params, "resultOffset": offset, "resultRecordCount": PAGE_SIZE}
        payload = _get_json(client, url, page_params)
        page = payload.get(collection_key) or []
        collected.extend(page)

        if not payload.get("exceededTransferLimit") or not page:
            return collected

        offset += len(page)
        log.info("tiger.paging", layer_id=layer_id, fetched=len(collected))


def fetch_subdivisions(
    vintage: int | None = None, *, client: httpx2.Client | None = None
) -> list[Municipality]:
    """Fetch every Maine county subdivision as attributes, without geometry."""
    owns_client = client is None
    active = client or _client()
    try:
        layer_id = resolve_layer_id(vintage, client=active)
        rows = _paged_query(
            active,
            layer_id,
            {
                "where": f"STATE='{MAINE_STATE_FIPS}'",
                "outFields": ",".join(ATTRIBUTE_FIELDS),
                "returnGeometry": "false",
                "f": "json",
            },
            "features",
        )

        municipalities = [_to_municipality(row["attributes"]) for row in rows]
        log.info(
            "tiger.subdivisions_fetched",
            count=len(municipalities),
            vintage=vintage or "current",
        )
        if not municipalities:
            raise TigerError(
                "TIGERweb returned no Maine subdivisions; refusing to write an empty set"
            )
        return municipalities
    finally:
        if owns_client:
            active.close()


def _to_municipality(attributes: dict[str, Any]) -> Municipality:
    """Convert one TIGERweb attribute row into a :class:`Municipality`."""
    lsadc = str(attributes.get("LSADC") or "").strip()
    cousubcc = str(attributes.get("COUSUBCC") or "").strip()
    muni_type = classify(lsadc, cousubcc)

    if muni_type.value == "other":
        log.warning(
            "tiger.unclassified_subdivision",
            geoid=attributes.get("GEOID"),
            name=attributes.get("NAME"),
            lsadc=lsadc,
            cousubcc=cousubcc,
        )

    return Municipality(
        geoid=str(attributes["GEOID"]),
        name=str(attributes["BASENAME"]).strip(),
        full_name=str(attributes["NAME"]).strip(),
        muni_type=muni_type,
        county_fips=str(attributes["COUNTY"]),
        land_area_m2=_as_int(attributes.get("AREALAND")),
        water_area_m2=_as_int(attributes.get("AREAWATER")),
        latitude=float(attributes["INTPTLAT"]),
        longitude=float(attributes["INTPTLON"]),
    )


def _as_int(value: Any) -> int:
    """TIGERweb returns the area fields as strings, and occasionally as null."""
    if value in (None, ""):
        return 0
    try:
        return max(int(float(value)), 0)
    except (TypeError, ValueError):
        return 0


def fetch_geometries(
    vintage: int | None = None,
    *,
    simplify_offset: float = DEFAULT_SIMPLIFY_OFFSET,
    client: httpx2.Client | None = None,
) -> list[MunicipalGeometry]:
    """Fetch simplified boundaries in WGS84, ready for a web map.

    Simplification happens server-side so the full-resolution 7 MB never
    crosses the wire. Any subdivision that comes back without geometry is an
    error rather than a skipped row: a choropleth missing an island town looks
    identical to one where that town has no news coverage.
    """
    owns_client = client is None
    active = client or _client()
    try:
        layer_id = resolve_layer_id(vintage, client=active)
        params: dict[str, Any] = {
            "where": f"STATE='{MAINE_STATE_FIPS}'",
            "outFields": "GEOID",
            "outSR": "4326",
            "geometryPrecision": "5",
            "f": "geojson",
        }
        if simplify_offset > 0:
            params["maxAllowableOffset"] = str(simplify_offset)

        features = _paged_query(active, layer_id, params, "features")

        geometries: list[MunicipalGeometry] = []
        missing: list[str] = []
        for feature in features:
            geoid = str((feature.get("properties") or {}).get("GEOID") or "")
            geometry = feature.get("geometry")
            if not geoid:
                continue
            if not geometry:
                missing.append(geoid)
                continue
            geometries.append(MunicipalGeometry(geoid=geoid, geometry=geometry))

        if missing:
            raise TigerError(
                f"{len(missing)} subdivision(s) came back with no geometry at "
                f"simplify_offset={simplify_offset} (e.g. {', '.join(missing[:5])}). "
                "Lower the offset; a missing boundary is indistinguishable from a "
                "town with no coverage once it is drawn."
            )

        log.info(
            "tiger.geometries_fetched",
            count=len(geometries),
            simplify_offset=simplify_offset,
            vintage=vintage or "current",
        )
        return geometries
    finally:
        if owns_client:
            active.close()


# --- Counties ----------------------------------------------------------------
# The coarser unit, fetched from its own service. Counties are what external
# benchmarks such as Medill publish at, so our municipality-level results have
# to be rollable up to them to be comparable.


def resolve_county_layer_id(*, client: httpx2.Client | None = None) -> int:
    """Find the top-level Counties layer id.

    Discovered rather than hardcoded, for the same reason as the subdivision
    layer: TIGERweb republishes vintages and the ids shift underneath.
    """
    owns_client = client is None
    active = client or _client()
    try:
        meta = _get_json(active, COUNTY_SERVICE_URL, {"f": "json"})
        for layer in meta.get("layers", []):
            if layer.get("parentLayerId") == -1 and layer.get("name") == COUNTY_LAYER_NAME:
                layer_id = int(layer["id"])
                log.info("tiger.county_layer_resolved", layer_id=layer_id)
                return layer_id
        raise TigerError(f"no top-level {COUNTY_LAYER_NAME!r} layer in {COUNTY_SERVICE_URL}")
    finally:
        if owns_client:
            active.close()


def _county_paged_query(
    client: httpx2.Client, layer_id: int, params: dict[str, Any]
) -> list[dict[str, Any]]:
    """``_paged_query`` against the county service. Maine's 16 fit one page."""
    url = f"{COUNTY_SERVICE_URL}/{layer_id}/query"
    collected: list[dict[str, Any]] = []
    offset = 0
    while True:
        payload = _get_json(
            client, url, {**params, "resultOffset": offset, "resultRecordCount": PAGE_SIZE}
        )
        page = payload.get("features") or []
        collected.extend(page)
        if not payload.get("exceededTransferLimit") or not page:
            return collected
        offset += len(page)


def fetch_counties(*, client: httpx2.Client | None = None) -> list[County]:
    """Fetch Maine's 16 counties as attributes, without geometry."""
    owns_client = client is None
    active = client or _client()
    try:
        layer_id = resolve_county_layer_id(client=active)
        rows = _county_paged_query(
            active,
            layer_id,
            {
                "where": f"STATE='{MAINE_STATE_FIPS}'",
                "outFields": ",".join(COUNTY_ATTRIBUTE_FIELDS),
                "returnGeometry": "false",
                "f": "json",
            },
        )

        counties = [
            County(
                geoid=str(a["GEOID"]),
                name=str(a["BASENAME"]).strip(),
                full_name=str(a["NAME"]).strip(),
                land_area_m2=_as_int(a.get("AREALAND")),
                water_area_m2=_as_int(a.get("AREAWATER")),
                latitude=float(a["INTPTLAT"]),
                longitude=float(a["INTPTLON"]),
            )
            for a in (row["attributes"] for row in rows)
        ]

        if not counties:
            raise TigerError("TIGERweb returned no Maine counties; refusing to write an empty set")
        log.info("tiger.counties_fetched", count=len(counties))
        return counties
    finally:
        if owns_client:
            active.close()


def fetch_county_geometries(
    *,
    simplify_offset: float = DEFAULT_SIMPLIFY_OFFSET,
    client: httpx2.Client | None = None,
) -> list[CountyGeometry]:
    """County boundaries in WGS84."""
    owns_client = client is None
    active = client or _client()
    try:
        layer_id = resolve_county_layer_id(client=active)
        params: dict[str, Any] = {
            "where": f"STATE='{MAINE_STATE_FIPS}'",
            "outFields": "GEOID",
            "outSR": "4326",
            "geometryPrecision": "5",
            "f": "geojson",
        }
        if simplify_offset > 0:
            params["maxAllowableOffset"] = str(simplify_offset)

        features = _county_paged_query(active, layer_id, params)

        geometries: list[CountyGeometry] = []
        missing: list[str] = []
        for feature in features:
            geoid = str((feature.get("properties") or {}).get("GEOID") or "")
            geometry = feature.get("geometry")
            if not geoid:
                continue
            if not geometry:
                missing.append(geoid)
                continue
            geometries.append(CountyGeometry(geoid=geoid, geometry=geometry))

        if missing:
            raise TigerError(
                f"{len(missing)} county/counties came back with no geometry at "
                f"simplify_offset={simplify_offset}. Lower the offset."
            )

        log.info("tiger.county_geometries_fetched", count=len(geometries))
        return geometries
    finally:
        if owns_client:
            active.close()
