"""Maine's own geography, for questions about the places rather than their news.

"How many counties does Maine have?", "which county is Machias in?", "how many
towns are in Washington County?" are reference questions. The agent may only
state what a fetch returns, so without this it had to refuse them. Everything
here comes from the project's boundary data (U.S. Census county subdivisions),
Census population estimates and the legislative district crosswalk - the same
files the map draws - never from the model's own knowledge.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Literal

from src.geo import Gazetteer, GeoStore
from src.geo import districts as legislative
from src.geo.gazetteer import MAINE_COUNTIES
from src.geo.schemas import Municipality
from src.query.fetches import MAX_ROWS, FetchResult
from src.query.news_fetches import resolve_county, resolve_place

SQ_M_PER_SQ_MI = 2_589_988.110336

# Plural labels for the kinds of county subdivision, in the order they are listed.
KIND_LABELS: dict[str, str] = {
    "city": "cities",
    "town": "towns",
    "plantation": "plantations",
    "township": "townships",
    "unorganized": "unorganized territories",
    "reservation": "tribal reservations",
    "gore": "gores",
}

Order = Literal["population", "name", "area"]


def _kind(place: Municipality) -> str:
    return str(getattr(place.muni_type, "value", place.muni_type))


def resolve_kind(value: str) -> str | None:
    """A kind of place from how a person or the model names it: "cities",
    "plantation", "unorganized territories"."""
    wanted = value.strip().lower()
    for kind, label in KIND_LABELS.items():
        if wanted in (kind, f"{kind}s", label):
            return kind
    # Looser second pass, after every exact form, so "townships" is never "town".
    for kind in KIND_LABELS:
        if wanted.startswith(kind):
            return kind
    return None


def _square_miles(area_m2: float) -> float:
    return round(area_m2 / SQ_M_PER_SQ_MI, 1)


# Singular labels, for a count of one.
KIND_LABEL_ONE: dict[str, str] = {
    "unorganized": "unorganized territory",
    "reservation": "tribal reservation",
}


def _breakdown(places: list[Municipality]) -> str:
    counts = Counter(_kind(place) for place in places)
    parts = [
        f"{counts[kind]} {label if counts[kind] != 1 else KIND_LABEL_ONE.get(kind, kind)}"
        for kind, label in KIND_LABELS.items()
        if counts[kind]
    ]
    return ", ".join(parts)


def _populations(geo: GeoStore) -> tuple[dict[str, int], str]:
    payload = geo.read_population() or {}
    values = payload.get("population") or {}
    return {str(k): int(v) for k, v in values.items()}, str(payload.get("estimate") or "")


def _district_names(
    geo: GeoStore,
) -> tuple[dict[legislative.Chamber, dict[str, list[str]]], dict[str, str]]:
    payload = geo.read_districts()
    names = {
        row["id"]: row.get("name") or row["id"]
        for chamber in legislative.CHAMBERS
        for row in (payload or {}).get("chambers", {}).get(chamber, [])
    }
    return legislative.districts_by_town(payload), names


def _place_row(
    place: Municipality, population: dict[str, int], shown: str | None = None
) -> dict[str, Any]:
    return {
        "place": shown or place.name,
        "kind": _kind(place),
        "county": f"{MAINE_COUNTIES.get(place.county_fips, place.county_fips)} County",
        "population": population.get(place.geoid),
        "land_sq_mi": _square_miles(place.land_area_m2),
    }


def _sort(rows: list[dict[str, Any]], order: Order, name_key: str) -> list[dict[str, Any]]:
    if order == "name":
        return sorted(rows, key=lambda row: str(row[name_key]))
    key = "population" if order == "population" else "land_sq_mi"
    return sorted(rows, key=lambda row: (row.get(key) is None, -(row.get(key) or 0)))


def maine_places(
    place: str | None = None,
    county: str | None = None,
    unit: Literal["counties", "places"] = "counties",
    kind: str | None = None,
    order: Order = "population",
    limit: int = 40,
    geo: GeoStore | None = None,
) -> FetchResult:
    """Counties, or the places in Maine or one county, or one place's facts."""
    geo = geo or GeoStore()
    places = geo.read_municipalities()
    population, estimate = _populations(geo)
    source = "U.S. Census county subdivisions" + (
        f"; populations are {estimate}" if estimate else ""
    )

    if kind:
        resolved = resolve_kind(kind)
        if resolved is None:
            return [], f"Unknown kind {kind!r}. Use one of: {', '.join(KIND_LABELS)}."
        kind = resolved

    # One named place: a town's facts, or a county's summary.
    if place:
        gazetteer = Gazetteer(places)
        geoid, shown, note = resolve_place(gazetteer, place)
        if geoid is None:
            return [], note
        if len(geoid) == 5:
            county, place = shown, None
        else:
            town = gazetteer.get(geoid)
            if town is None:  # pragma: no cover - resolve_place found it
                return [], f"No Maine town called {place!r}."
            row = _place_row(town, population, shown)
            by_town, names = _district_names(geo)
            for chamber in legislative.CHAMBERS:
                ids = by_town.get(chamber, {}).get(geoid, [])
                row[f"{chamber}_districts"] = ", ".join(names.get(i, i) for i in ids) or None
            return [row], f"From {source}."

    # Places, within one county or statewide.
    if county or unit == "places":
        scope = places
        where = "Maine"
        if county:
            county_geoid, where, note = resolve_county(county)
            if county_geoid is None:
                return [], note
            scope = [p for p in places if p.county_fips == county_geoid[2:]]
        total_population = sum(population.get(p.geoid, 0) for p in scope)
        summary = (
            f"{where} has {len(scope)} county subdivisions ({_breakdown(scope)}), "
            f"population {total_population:,}."
        )
        if kind:
            scope = [p for p in scope if _kind(p) == kind]
            summary += f" {len(scope)} of them are {KIND_LABELS[kind]}."
        limit = max(1, min(limit, MAX_ROWS))
        rows = _sort([_place_row(p, population) for p in scope], order, "place")
        shown_note = f" Showing {limit} of {len(rows)}, by {order}." if len(rows) > limit else ""
        return rows[:limit], f"{summary}{shown_note} From {source}."

    # The counties.
    by_county: dict[str, list[Municipality]] = {fips: [] for fips in MAINE_COUNTIES}
    for town in places:
        by_county.setdefault(town.county_fips, []).append(town)
    rows = []
    for fips, name in MAINE_COUNTIES.items():
        members = by_county.get(fips, [])
        rows.append(
            {
                "county": f"{name} County",
                "subdivisions": len(members),
                "cities": sum(_kind(p) == "city" for p in members),
                "towns": sum(_kind(p) == "town" for p in members),
                "plantations": sum(_kind(p) == "plantation" for p in members),
                "population": sum(population.get(p.geoid, 0) for p in members) or None,
                "land_sq_mi": _square_miles(sum(p.land_area_m2 for p in members)),
            }
        )
    note = (
        f"Maine has {len(MAINE_COUNTIES)} counties and {len(places)} county subdivisions "
        f"({_breakdown(places)}). From {source}."
    )
    return _sort(rows, order, "county"), note
