"""Read-side views over the news pipeline, for the API and the map.

Two views, and they count different things on purpose:

``about``      stories **about** a place: one count per story group, so a
               syndicated story counts once however many outlets ran it.
``published``  stories **published from** a place: one count per outlet copy,
               placed at the outlet's home town. Syndication counts at every
               outlet that ran it, because each of them did publish it.

Every town gets a value, zero included. Every story in the window was looked
at, so a zero is a measured result - but a measurement of Media Cloud's index,
not of Maine. The caveat that rides with each response says so, and the map
labels zero accordingly rather than as "no coverage".

County values are computed here rather than summed from towns in the browser:
a story about Bangor and Brewer is one Penobscot County story, not two.
"""

from __future__ import annotations

import json
from collections import defaultdict
from functools import lru_cache
from typing import Any, Literal

from src.geo import Gazetteer, GeoStore
from src.geo.schemas import Municipality
from src.news.outlets import outlet_for
from src.news.store import NewsStore
from src.utils.config import MAINE_STATE_FIPS

View = Literal["about", "published"]

CAVEAT = (
    "Counts come from Media Cloud's index of Maine outlets for this window, not from "
    "every newsroom in Maine. Media Cloud indexes larger outlets thoroughly and many "
    "small weeklies not at all, so a town with no stories here may still have local "
    "news. Places were tagged by Claude from article text (or the headline where text "
    "was unavailable) and checked against Census boundaries."
)


@lru_cache(maxsize=1)
def _gazetteer() -> Gazetteer:
    return Gazetteer(GeoStore().read_municipalities())


def _county_of(geoid: str) -> str:
    return geoid[:5]


def home_geoid(domain: str, gazetteer: Gazetteer | None = None) -> tuple[str | None, bool]:
    """(town GEOID, verified) for an outlet's home town, if it resolves in Maine."""
    outlet = outlet_for(domain)
    if outlet is None or not outlet.home_town or not outlet.maine:
        return None, False
    match = (gazetteer or _gazetteer()).resolve(outlet.home_town)
    return match.geoid, outlet.verified


def coverage(
    store: NewsStore,
    view: View,
    *,
    include_mentioned: bool = False,
    municipalities: list[Municipality] | None = None,
) -> dict[str, Any]:
    municipalities = municipalities or GeoStore().read_municipalities()
    gazetteer = Gazetteer(municipalities)
    towns: dict[str, set[str] | int] = {}
    counties: dict[str, set[str] | int] = {}

    if view == "about":
        town_groups: dict[str, set[str]] = defaultdict(set)
        county_groups: dict[str, set[str]] = defaultdict(set)
        for tag in store.geotags():
            if tag["role"] != "primary" and not include_mentioned:
                continue
            if len(tag["geoid"]) == 10:
                town_groups[tag["geoid"]].add(tag["group_id"])
                county_groups[_county_of(tag["geoid"])].add(tag["group_id"])
            else:
                county_groups[tag["geoid"]].add(tag["group_id"])
        towns = {m.geoid: len(town_groups.get(m.geoid, ())) for m in municipalities}
        counties = {f"{MAINE_STATE_FIPS}{m.county_fips}": 0 for m in municipalities} | {
            county: len(groups) for county, groups in county_groups.items()
        }
    else:
        copies: dict[str, int] = defaultdict(int)
        for story in store.stories():
            geoid, _ = home_geoid(story["domain"], gazetteer)
            if geoid:
                copies[geoid] += 1
        towns = {m.geoid: copies.get(m.geoid, 0) for m in municipalities}
        county_totals: dict[str, int] = defaultdict(int)
        for geoid, value in towns.items():
            county_totals[_county_of(geoid)] += value
        counties = dict(county_totals)

    return {
        "view": view,
        "include_mentioned": include_mentioned,
        "window": store.get_meta("window"),
        "town_values": towns,
        "county_values": counties,
        "breaks": breaks_for([v for v in towns.values() if v > 0]),
        "county_breaks": breaks_for([v for v in counties.values() if v > 0]),
        "caveat": CAVEAT,
    }


def breaks_for(values: list[int], classes: int = 5) -> list[int]:
    """Upper bounds of quantile classes over the positive values.

    Quantiles rather than equal intervals because story counts are heavily
    skewed: Portland and Bangor would otherwise take the top class alone and
    leave every other town in the palest one.
    """
    if not values:
        return []
    ordered = sorted(values)
    bounds: list[int] = []
    for index in range(1, classes):
        bound = ordered[min(len(ordered) - 1, int(len(ordered) * index / classes))]
        if not bounds or bound > bounds[-1]:
            bounds.append(bound)
    if ordered[-1] > (bounds[-1] if bounds else 0):
        bounds.append(ordered[-1])
    return bounds


def stories_for(
    store: NewsStore,
    geoid: str,
    view: View,
    *,
    include_mentioned: bool = False,
    limit: int = 200,
    gazetteer: Gazetteer | None = None,
) -> dict[str, Any]:
    """The stories behind one place's count, newest first."""
    groups = {group["group_id"]: group for group in store.groups()}
    runs = store.geotag_runs()
    is_county = len(geoid) == 5
    rows: list[dict[str, Any]] = []

    if view == "about":
        by_group: dict[str, dict[str, Any]] = {}
        for tag in store.geotags():
            if tag["role"] != "primary" and not include_mentioned:
                continue
            hit = tag["geoid"] == geoid or (
                is_county and len(tag["geoid"]) == 10 and _county_of(tag["geoid"]) == geoid
            )
            if not hit:
                continue
            current = by_group.get(tag["group_id"])
            if current is None or (current["role"] == "mentioned" and tag["role"] == "primary"):
                by_group[tag["group_id"]] = tag
        for group_id, tag in by_group.items():
            group = groups.get(group_id)
            if group is None:
                continue
            rows.append(_story_payload(group, runs.get(group_id), tag))
    else:
        for group in groups.values():
            outlets_here = [
                member
                for member in group["members"]
                if (home := home_geoid(member["domain"], gazetteer)[0])
                and (home == geoid or (is_county and _county_of(home) == geoid))
            ]
            if outlets_here:
                rows.append(_story_payload(group, runs.get(group["group_id"]), None, outlets_here))

    rows.sort(key=lambda row: row["published_at"], reverse=True)
    return {"geoid": geoid, "view": view, "total": len(rows), "stories": rows[:limit]}


def _story_payload(
    group: dict[str, Any],
    run: dict[str, Any] | None,
    tag: dict[str, Any] | None,
    members: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    canonical = group["canonical"]
    shown = members or group["members"]
    return {
        "group_id": group["group_id"],
        "title": canonical["title"],
        "url": canonical["url"],
        "published_at": canonical["published_at"],
        "outlets": sorted({member["domain"] for member in shown}),
        "copies": len(group["members"]),
        "role": tag["role"] if tag else None,
        "evidence": tag["evidence"] if tag else None,
        "scope": run["scope"] if run else None,
        "input_basis": run["input_basis"] if run else None,
    }


def summary(store: NewsStore) -> dict[str, Any]:
    """Pipeline state for the interface's banner and for ``news status``."""
    counts = store.counts()
    domains: dict[str, int] = defaultdict(int)
    for story in store.stories():
        domains[story["domain"]] += 1

    uncatalogued = sorted(d for d in domains if outlet_for(d) is None)
    unverified = sorted(d for d in domains if (o := outlet_for(d)) is not None and not o.verified)
    unresolved: dict[str, int] = defaultdict(int)
    for run in store.geotag_runs().values():
        for entry in json.loads(run["unresolved"] or "[]"):
            label = entry.get("name", "") + (f" ({entry['county']})" if entry.get("county") else "")
            unresolved[label] += 1

    return {
        "window": store.get_meta("window"),
        "ingested_at": store.get_meta("ingested_at"),
        "counts": counts,
        "outlets": dict(sorted(domains.items(), key=lambda item: -item[1])),
        "uncatalogued_outlets": uncatalogued,
        "unverified_home_towns": unverified,
        "top_unresolved_places": sorted(unresolved.items(), key=lambda item: -item[1])[:25],
        "caveat": CAVEAT,
    }


def network(
    store: NewsStore,
    *,
    municipalities: list[Municipality] | None = None,
    county_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """The outlet-to-place coverage graph, unfiltered.

    A link joins an outlet to a place it published stories about, broken down
    by tag role and story scope so the interface can filter on both without
    another request. ``stories`` counts distinct story groups: an outlet that
    ran the same story twice covered the place once.

    Every town is returned, including those no story was tagged to. The
    interface decides whether to draw them; leaving them out here would make a
    news desert indistinguishable from a town that was never in the data.
    """
    if municipalities is None:
        municipalities = GeoStore().read_municipalities()
    if county_names is None:
        county_names = {c.geoid: c.full_name for c in GeoStore().read_counties()}
    gazetteer = Gazetteer(municipalities)

    members_by_group: dict[str, set[str]] = defaultdict(set)
    copies: dict[str, int] = defaultdict(int)
    for group in store.groups():
        for member in group["members"]:
            members_by_group[group["group_id"]].add(member["domain"])
            copies[member["domain"]] += 1
    scopes = {gid: run["scope"] for gid, run in store.geotag_runs().items()}

    # (outlet, place, role, scope) -> distinct groups
    link_groups: dict[tuple[str, str, str, str], set[str]] = defaultdict(set)
    # Same, rolled up to the subject county. Counted from the stories rather
    # than summed from town links: a story about Bangor and Brewer is one
    # Penobscot story, not two.
    county_groups: dict[tuple[str, str, str, str], set[str]] = defaultdict(set)
    place_groups: dict[str, set[str]] = defaultdict(set)
    outlet_groups: dict[str, set[str]] = defaultdict(set)
    for tag in store.geotags():
        scope = scopes.get(tag["group_id"]) or "unknown"
        place_groups[tag["geoid"]].add(tag["group_id"])
        for domain in members_by_group.get(tag["group_id"], ()):
            link_groups[(domain, tag["geoid"], tag["role"], scope)].add(tag["group_id"])
            county = _county_of(tag["geoid"])
            county_groups[(domain, county, tag["role"], scope)].add(tag["group_id"])
            outlet_groups[domain].add(tag["group_id"])

    outlets = []
    for domain, count in sorted(copies.items(), key=lambda item: -item[1]):
        outlet = outlet_for(domain)
        outlets.append(
            {
                "id": f"o:{domain}",
                "domain": domain,
                "home_town": outlet.home_town if outlet else None,
                "home_geoid": home_geoid(domain, gazetteer)[0],
                "home_county": outlet.home_county if outlet else None,
                "reach": outlet.reach if outlet else "local",
                "verified": outlet.verified if outlet else False,
                "stories": count,
                "tagged_stories": len(outlet_groups.get(domain, ())),
            }
        )

    places = [
        {
            "id": f"p:{m.geoid}",
            "geoid": m.geoid,
            "name": m.full_name,
            "kind": "town",
            "county_geoid": _county_of(m.geoid),
            "county": county_names.get(_county_of(m.geoid), ""),
            "muni_type": m.muni_type.value,
            "stories": len(place_groups.get(m.geoid, ())),
        }
        for m in municipalities
    ]
    places += [
        {
            "id": f"p:{geoid}",
            "geoid": geoid,
            "name": name,
            "kind": "county",
            "county_geoid": geoid,
            "county": name,
            "muni_type": "county",
            "stories": len(place_groups.get(geoid, ())),
        }
        for geoid, name in sorted(county_names.items())
    ]

    links = [
        {
            "source": f"o:{domain}",
            "target": f"p:{geoid}",
            "role": role,
            "scope": scope,
            "stories": len(groups),
        }
        for (domain, geoid, role, scope), groups in sorted(link_groups.items())
    ]

    runs = store.geotag_runs()
    return {
        "window": store.get_meta("window"),
        "outlets": outlets,
        "places": places,
        "links": links,
        "county_links": [
            {
                "source": f"o:{domain}",
                "county_geoid": county,
                "role": role,
                "scope": scope,
                "stories": len(groups),
            }
            for (domain, county, role, scope), groups in sorted(county_groups.items())
        ],
        "tagged_groups": sum(1 for run in runs.values() if run["status"] == "ok"),
        "total_groups": store.counts()["groups"],
        "caveat": CAVEAT,
    }
