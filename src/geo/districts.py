"""Maine's state legislative districts, and which towns each one holds.

The 151 House and 35 Senate districts come from TIGERweb's Legislative service,
the same Census source as the towns and counties. Unlike a county, a district
is not a set of whole towns: Portland alone is split across several House
districts, and small towns are grouped into one. So the map cannot roll towns
up by slicing a GEOID, and needs a crosswalk.

The crosswalk is exact rather than estimated. Districts are drawn from Census
blocks, and every block also lies inside exactly one county subdivision, so
placing each 2020 block in its town and its district says which towns each
district holds and how many of a split town's residents live in each part.
Water-only blocks are left out, so a district line through a bay does not
split the island town across it.

Deterministic, no language model, re-runnable with ``python main.py geo
districts``. Shapely is imported only where the crosswalk is built: the
deployed API reads the files this writes and never builds them.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx2

from src.geo import tiger
from src.utils.config import MAINE_STATE_FIPS
from src.utils.logger import get_logger

log = get_logger(__name__)

Chamber = Literal["house", "senate"]
CHAMBERS: tuple[Chamber, ...] = ("house", "senate")

LEGISLATIVE_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"
)
BLOCKS_URL = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Tracts_Blocks/MapServer"
BLOCK_LAYER_NAME = "2020 Census Blocks"

# Top-level layers are named "2026 State Legislative Districts - Lower"; the
# year moves with each vintage, so the newest one is picked by pattern.
_LAYER_NAME = re.compile(r"^(\d{4}) State Legislative Districts - (Upper|Lower)$")
_CHAMBER_SUFFIX: dict[Chamber, str] = {"house": "Lower", "senate": "Upper"}
_PREFIX: dict[Chamber, str] = {"house": "H", "senate": "S"}

# "H007" or "S030". Not a GEOID: a district's Census GEOID is five digits, the
# same shape as a county's, and the two must never be confused in a request.
DISTRICT_ID = re.compile(r"^[HS]\d{3}$")

# Blocks per request. The server allows 100,000; this keeps each response a
# few megabytes and still covers Maine's ~47,000 blocks in a handful of pages.
BLOCK_PAGE_SIZE = 10_000

# A town with no residents is placed by land instead, and a sliver of it under
# this share is a boundary artefact rather than a real part.
MIN_LAND_SHARE = 0.01


class DistrictError(RuntimeError):
    """Raised when the districts or blocks cannot be fetched or do not add up."""


def district_id(chamber: Chamber, number: int) -> str:
    return f"{_PREFIX[chamber]}{number:03d}"


def chamber_of(district: str) -> Chamber:
    return "house" if district.startswith("H") else "senate"


def district_name(chamber: Chamber, number: int) -> str:
    return f"{'House' if chamber == 'house' else 'Senate'} District {number}"


# --- fetching -----------------------------------------------------------------


def resolve_layers(client: httpx2.Client) -> tuple[str, dict[Chamber, int]]:
    """The newest vintage's layer id for each chamber, and that vintage."""
    meta = tiger._get_json(client, LEGISLATIVE_URL, {"f": "json"})
    found: dict[str, dict[Chamber, int]] = defaultdict(dict)
    for layer in meta.get("layers", []):
        match = _LAYER_NAME.match(str(layer.get("name", "")))
        if match and layer.get("parentLayerId") == -1:
            year, suffix = match.groups()
            for chamber, wanted in _CHAMBER_SUFFIX.items():
                if suffix == wanted:
                    found[year][chamber] = int(layer["id"])
    complete = sorted(year for year, layers in found.items() if len(layers) == len(CHAMBERS))
    if not complete:
        raise DistrictError(f"no top-level state legislative district layers in {LEGISLATIVE_URL}")
    year = complete[-1]
    log.info("districts.layers_resolved", vintage=year, layers=found[year])
    return year, found[year]


def _paged(
    client: httpx2.Client, url: str, params: dict[str, Any], page_size: int
) -> list[dict[str, Any]]:
    """Every feature a query matches, following ``exceededTransferLimit``."""
    collected: list[dict[str, Any]] = []
    while True:
        payload = tiger._get_json(
            client, url, {**params, "resultOffset": len(collected), "resultRecordCount": page_size}
        )
        page = payload.get("features") or []
        collected.extend(page)
        if not payload.get("exceededTransferLimit") or not page:
            return collected


def fetch_district_features(
    client: httpx2.Client, layer_id: int, chamber: Chamber, simplify_offset: float
) -> list[dict[str, Any]]:
    """One chamber's districts as GeoJSON features keyed by district id.

    ``simplify_offset`` 0 returns full resolution, which the crosswalk needs;
    the map gets the same 0.001 degrees as the towns.
    """
    params: dict[str, Any] = {
        "where": f"STATE='{MAINE_STATE_FIPS}'",
        "outFields": "GEOID,BASENAME",
        "outSR": "4326",
        "geometryPrecision": "5" if simplify_offset else "6",
        "f": "geojson",
    }
    if simplify_offset > 0:
        params["maxAllowableOffset"] = str(simplify_offset)
    rows = _paged(client, f"{LEGISLATIVE_URL}/{layer_id}/query", params, tiger.PAGE_SIZE)
    features = []
    for row in rows:
        basename = str((row.get("properties") or {}).get("BASENAME") or "").strip()
        if not basename.isdigit() or not row.get("geometry"):
            raise DistrictError(f"{chamber} district without a number or geometry: {basename!r}")
        features.append(
            {
                "type": "Feature",
                "properties": {"geoid": district_id(chamber, int(basename))},
                "geometry": row["geometry"],
            }
        )
    return sorted(features, key=lambda f: f["properties"]["geoid"])


@dataclass(frozen=True)
class Block:
    """A 2020 Census block, reduced to the point and the counts the crosswalk needs."""

    lon: float
    lat: float
    population: int
    land_m2: int


def fetch_blocks(client: httpx2.Client) -> list[Block]:
    """Every Maine block with land, at its internal point."""
    meta = tiger._get_json(client, BLOCKS_URL, {"f": "json"})
    layer_id = next(
        (
            int(layer["id"])
            for layer in meta.get("layers", [])
            if layer.get("parentLayerId") == -1 and layer.get("name") == BLOCK_LAYER_NAME
        ),
        None,
    )
    if layer_id is None:
        raise DistrictError(f"no top-level {BLOCK_LAYER_NAME!r} layer in {BLOCKS_URL}")
    rows = _paged(
        client,
        f"{BLOCKS_URL}/{layer_id}/query",
        {
            "where": f"STATE='{MAINE_STATE_FIPS}' AND AREALAND>0",
            "outFields": "POP100,AREALAND,INTPTLAT,INTPTLON",
            "returnGeometry": "false",
            "f": "json",
        },
        BLOCK_PAGE_SIZE,
    )
    blocks = [
        Block(
            lon=float(a["INTPTLON"]),
            lat=float(a["INTPTLAT"]),
            population=tiger._as_int(a.get("POP100")),
            land_m2=tiger._as_int(a.get("AREALAND")),
        )
        for a in (row["attributes"] for row in rows)
    ]
    log.info("districts.blocks_fetched", blocks=len(blocks))
    return blocks


# --- the crosswalk --------------------------------------------------------------


def _place(blocks: Sequence[Block], polygons: dict[str, Any]) -> list[str | None]:
    """The id of the polygon each block's point falls in, or None."""
    import numpy as np
    import shapely
    from shapely.geometry import shape

    ids = list(polygons)
    tree = shapely.STRtree([shape(polygons[i]) for i in ids])
    points = shapely.points(np.array([(b.lon, b.lat) for b in blocks]))
    placed: list[str | None] = [None] * len(blocks)
    for point, polygon in zip(*tree.query(points, predicate="intersects"), strict=True):
        # A point exactly on a shared edge touches both; the first is as good.
        if placed[point] is None:
            placed[point] = ids[polygon]
    return placed


def build_crosswalk(
    blocks: Sequence[Block],
    towns: dict[str, Any],
    districts: dict[str, Any],
    town_points: dict[str, tuple[float, float]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Each district's towns, with the share of each town's residents inside it.

    ``towns`` and ``districts`` map an id to a GeoJSON geometry. A town with
    residents belongs to a district that holds at least one of them; a town
    with none, by land. A town with no land block at all (a water-only
    subdivision) is placed by its point in ``town_points``, (lon, lat).
    Returns the districts, sorted by id, and how many blocks and residents
    fell outside every town or district (none, when the boundaries agree).
    """
    town_of = _place(blocks, towns)
    district_of = _place(blocks, districts)

    pieces: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    town_total: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    district_population: dict[str, int] = defaultdict(int)
    unplaced = {"blocks": 0, "population": 0}
    for block, town, district in zip(blocks, town_of, district_of, strict=True):
        if town is None or district is None:
            unplaced["blocks"] += 1
            unplaced["population"] += block.population
            continue
        piece = pieces[(town, district)]
        piece[0] += block.population
        piece[1] += block.land_m2
        town_total[town][0] += block.population
        town_total[town][1] += block.land_m2
        district_population[district] += block.population

    members: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for (town, district), (population, land) in pieces.items():
        total_population, total_land = town_total[town]
        if total_population:
            share = population / total_population
            if population == 0:
                continue
        else:
            share = land / total_land if total_land else 0.0
            if share < MIN_LAND_SHARE:
                continue
        members[district].append(
            {"geoid": town, "population": population, "share": round(share, 4)}
        )

    blockless = sorted(set(town_points or {}) - set(town_total))
    if town_points and blockless:
        points = [Block(*town_points[town], population=0, land_m2=0) for town in blockless]
        for town, district in zip(blockless, _place(points, districts), strict=True):
            if district is not None:
                members[district].append({"geoid": town, "population": 0, "share": 1.0})

    rows = [
        {
            "id": district,
            "population": district_population.get(district, 0),
            "towns": sorted(members.get(district, []), key=lambda m: -m["population"]),
        }
        for district in sorted(districts)
    ]
    return rows, unplaced


def fetch(
    town_points: dict[str, tuple[float, float]],
    town_geometries: dict[str, Any] | None = None,
    *,
    simplify_offset: float = tiger.DEFAULT_SIMPLIFY_OFFSET,
) -> tuple[dict[str, Any], dict[Chamber, dict[str, Any]]]:
    """Everything ``geo districts`` writes: the crosswalk payload and the map boundaries.

    ``town_points`` are each town's internal point, (lon, lat), for the towns
    no land block falls in. ``town_geometries`` (GEOID to full-resolution
    geometry) can be passed in; otherwise they are fetched, unsimplified, so a
    block near a town line is placed on the right side of it.
    """
    with tiger._client() as client:
        vintage, layers = resolve_layers(client)
        if town_geometries is None:
            town_geometries = {
                g.geoid: g.geometry
                for g in tiger.fetch_geometries(simplify_offset=0, client=client)
            }
        blocks = fetch_blocks(client)
        chambers: dict[str, list[dict[str, Any]]] = {}
        boundaries: dict[Chamber, dict[str, Any]] = {}
        unplaced: dict[str, dict[str, int]] = {}
        for chamber in CHAMBERS:
            exact = fetch_district_features(client, layers[chamber], chamber, 0)
            rows, unplaced[chamber] = build_crosswalk(
                blocks,
                town_geometries,
                {f["properties"]["geoid"]: f["geometry"] for f in exact},
                town_points,
            )
            for row in rows:
                number = int(row["id"][1:])
                row["number"] = number
                row["name"] = district_name(chamber, number)
            chambers[chamber] = rows
            boundaries[chamber] = {
                "type": "FeatureCollection",
                "features": fetch_district_features(
                    client, layers[chamber], chamber, simplify_offset
                ),
            }

    payload = {
        "vintage": vintage,
        "source": LEGISLATIVE_URL,
        "blocks_source": f"{BLOCKS_URL} ({BLOCK_LAYER_NAME})",
        "population": "2020 Census, by block",
        "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "simplify_offset": simplify_offset,
        "unplaced": unplaced,
        "chambers": chambers,
    }
    return payload, boundaries


def check(payload: dict[str, Any], town_geoids: Iterable[str]) -> list[str]:
    """What does not add up, as sentences; empty when every town and district is placed."""
    problems: list[str] = []
    towns = set(town_geoids)
    for chamber in CHAMBERS:
        rows = payload["chambers"].get(chamber, [])
        empty = [row["id"] for row in rows if not row["towns"]]
        if empty:
            problems.append(f"{chamber}: {len(empty)} districts hold no town ({', '.join(empty)})")
        placed = {town["geoid"] for row in rows for town in row["towns"]}
        missing = sorted(towns - placed)
        if missing:
            problems.append(
                f"{chamber}: {len(missing)} towns are in no district ({', '.join(missing[:8])})"
            )
        lost = payload.get("unplaced", {}).get(chamber, {}).get("population", 0)
        if lost:
            problems.append(f"{chamber}: {lost:,} residents fell outside every town or district")
    return problems


# --- reading ------------------------------------------------------------------


def towns_by_district(payload: dict[str, Any] | None) -> dict[str, list[dict[str, Any]]]:
    """District id to its towns, both chambers together (the ids never collide)."""
    if not payload:
        return {}
    return {
        row["id"]: row["towns"]
        for chamber in CHAMBERS
        for row in payload["chambers"].get(chamber, [])
    }


def districts_by_town(payload: dict[str, Any] | None) -> dict[Chamber, dict[str, list[str]]]:
    """For each chamber, town GEOID to the districts it lies in (several when split)."""
    lookup: dict[Chamber, dict[str, list[str]]] = {chamber: {} for chamber in CHAMBERS}
    if not payload:
        return lookup
    for chamber in CHAMBERS:
        for row in payload["chambers"].get(chamber, []):
            for town in row["towns"]:
                lookup[chamber].setdefault(town["geoid"], []).append(row["id"])
    return lookup


def district_numbers(payload: dict[str, Any] | None) -> dict[Chamber, dict[str, list[int]]]:
    """For each chamber, town GEOID to its district numbers, lowest first.

    The form the exports use: "House district 113" is how the Legislature and
    its voters name a seat, and a split town lists every district it is in.
    """
    return {
        chamber: {town: sorted(int(d[1:]) for d in ids) for town, ids in towns.items()}
        for chamber, towns in districts_by_town(payload).items()
    }


def district_ids(payload: dict[str, Any] | None) -> dict[Chamber, list[str]]:
    if not payload:
        return {chamber: [] for chamber in CHAMBERS}
    return {
        chamber: [row["id"] for row in payload["chambers"].get(chamber, [])] for chamber in CHAMBERS
    }
