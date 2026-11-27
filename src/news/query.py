"""Read-side views over the news pipeline, for the API and the map.

Two views, both counting distinct stories about Maine:

``about``      stories **about** a place: one count per story group, so a
               syndicated story counts once however many outlets ran it.
``published``  stories **published from** a place: each story about Maine
               counted once, at the home town of the outlet that published it
               first. The Network tab's flow view credits stories the same
               way, so the two agree.

A story is about Maine when its scope is local, regional or statewide and it
is tagged to a Maine place. Every count here, in the Network tab, in the
desert map and in the Ask tab's news tools uses that one definition, so the
same question gets the same number wherever it is asked.

Every town gets a value, zero included. Every story in the window was looked
at, so a zero is a measured result - but a measurement of Media Cloud's index,
not of Maine. The caveat that rides with each response says so, and the map
labels zero accordingly rather than as "no coverage".

County values are computed here rather than summed from towns in the browser:
a story about Bangor and Brewer is one Penobscot County story, not two.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from functools import lru_cache
from typing import Any, Literal

from src.geo import Gazetteer, GeoStore
from src.geo import districts as legislative
from src.geo.gazetteer import display_names
from src.geo.schemas import Municipality
from src.news.outlets import outlet_for
from src.news.store import NewsStore
from src.prompts.topic_prompts import TOPICS
from src.utils.config import MAINE_STATE_FIPS

View = Literal["about", "published"]

# The main topic of a geotagged story whose topics have not been classified yet.
UNCLASSIFIED = "unclassified"

# Story scopes that count as news about Maine. National and out-of-state
# stories are left out of every count, even when they name a Maine town.
MAINE_SCOPES = frozenset({"local", "regional", "statewide"})


def maine_story_ids(store: NewsStore) -> set[str]:
    """Story groups whose scope makes them news about Maine."""
    return {
        group_id
        for group_id, run in store.geotag_runs().items()
        if run["status"] == "ok" and run["scope"] in MAINE_SCOPES
    }


def stories_in_view(store: NewsStore, *, include_mentioned: bool = False) -> set[str]:
    """Stories about Maine that are tagged to at least one Maine place."""
    maine = maine_story_ids(store)
    return {
        tag["group_id"]
        for tag in store.geotags()
        if tag["group_id"] in maine and (tag["role"] == "primary" or include_mentioned)
    }


def stories_between(
    store: NewsStore, start: str | None = None, end: str | None = None
) -> set[str] | None:
    """Stories dated between two days, inclusive, or None when neither is set.

    A story's day is the date its listing shows, its canonical copy's, so a
    story listed under a range is always dated inside it. Either bound may be
    left out: from a day on, or up to one.
    """
    if start is None and end is None:
        return None
    return {
        group_id
        for group_id, day in store.group_days().items()
        if (start is None or day >= start) and (end is None or day <= end)
    }


# What the window's stories are about, in the order the interface lists them.
# Every distinct story falls in exactly one, so they add up to the total.
BREAKDOWN = (
    ("on_map", "About a Maine place", "on the map and in the Network tab"),
    ("mentioned", "Mention a Maine place in passing", "shown with “include mentions”"),
    ("no_place", "Maine news with no specific place", "statewide: no town or county to map"),
    ("national", "National news", "not about Maine"),
    ("outside", "About somewhere outside Maine", "not about Maine"),
    ("untagged", "Not tagged yet", "waiting for the next tagging run"),
)


def story_breakdown(
    store: NewsStore, start: str | None = None, end: str | None = None
) -> list[dict[str, Any]]:
    """Every distinct story in exactly one of BREAKDOWN's groups, by the same
    definitions every count uses: only ``on_map`` stories are counted on maps."""
    period = stories_between(store, start, end)
    runs = store.geotag_runs()
    primary: set[str] = set()
    mentioned: set[str] = set()
    for tag in store.geotags():
        (primary if tag["role"] == "primary" else mentioned).add(tag["group_id"])
    counts: dict[str, int] = defaultdict(int)
    for group in store.groups():
        group_id = group["group_id"]
        if period is not None and group_id not in period:
            continue
        run = runs.get(group_id)
        if run is None or run["status"] != "ok":
            counts["untagged"] += 1
        elif run["scope"] in MAINE_SCOPES:
            if group_id in primary:
                counts["on_map"] += 1
            elif group_id in mentioned:
                counts["mentioned"] += 1
            else:
                counts["no_place"] += 1
        elif run["scope"] == "national":
            counts["national"] += 1
        else:
            counts["outside"] += 1
    return [
        {"id": key, "label": label, "note": note, "stories": counts.get(key, 0)}
        for key, label, note in BREAKDOWN
        if key != "untagged" or counts.get(key)
    ]


def first_publishers(store: NewsStore) -> dict[str, list[str]]:
    """Each story's outlets, the one that published it first leading.

    A story many outlets ran is credited to one newsroom wherever a view needs
    a single source: the earliest copy, the copy Claude read on a tie, then
    alphabetical, so the order is the same on every machine.
    """
    order: dict[str, list[str]] = {}
    for group in store.groups():
        canonical = group.get("canonical", {}).get("id")
        first: dict[str, tuple[str, int]] = {}
        for member in group["members"]:
            key = (member["published_at"] or "", 0 if member["id"] == canonical else 1)
            if member["domain"] not in first or key < first[member["domain"]]:
                first[member["domain"]] = key
        order[group["group_id"]] = sorted(first, key=lambda d: (first[d], d))
    return order


CAVEAT = (
    "Counts come from Media Cloud's index of Maine outlets for this window, not from "
    "every newsroom in Maine. Media Cloud indexes larger outlets thoroughly and many "
    "small weeklies not at all, so a town with no stories here may still have local "
    "news. Places and topics were tagged by Claude from article text (or the headline "
    "where text was unavailable); places were checked against Census boundaries."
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
    topic: str | None = None,
    start: str | None = None,
    end: str | None = None,
    districts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Per-town, per-county and per-district counts; ``topic`` keeps stories with
    that main topic, ``start`` and ``end`` the stories dated between them.

    A story about a town counts once in every district holding any of its
    residents, so a story about Portland is in each of its House districts. A
    story tagged only with a county cannot be placed in a district.
    """
    municipalities = municipalities or GeoStore().read_municipalities()
    if districts is None:
        districts = GeoStore().read_districts()
    in_districts = legislative.districts_by_town(districts)
    gazetteer = Gazetteer(municipalities)
    towns: dict[str, int] = {}
    counties: dict[str, int] = {}
    district_totals: dict[str, int] = defaultdict(int)
    keep_group: set[str] | None = None
    if topic is not None:
        keep_group = {
            group_id for group_id, entry in store.story_topics().items() if entry["main"] == topic
        }
    period = stories_between(store, start, end)
    if period is not None:
        keep_group = period if keep_group is None else keep_group & period

    maine = maine_story_ids(store)
    if view == "about":
        town_groups: dict[str, set[str]] = defaultdict(set)
        county_groups: dict[str, set[str]] = defaultdict(set)
        district_groups: dict[str, set[str]] = defaultdict(set)
        for tag in store.geotags():
            if tag["role"] != "primary" and not include_mentioned:
                continue
            if tag["group_id"] not in maine:
                continue
            if keep_group is not None and tag["group_id"] not in keep_group:
                continue
            if len(tag["geoid"]) == 10:
                town_groups[tag["geoid"]].add(tag["group_id"])
                county_groups[_county_of(tag["geoid"])].add(tag["group_id"])
                for chamber in legislative.CHAMBERS:
                    for district in in_districts[chamber].get(tag["geoid"], ()):
                        district_groups[district].add(tag["group_id"])
            else:
                county_groups[tag["geoid"]].add(tag["group_id"])
        towns = {m.geoid: len(town_groups.get(m.geoid, ())) for m in municipalities}
        counties = {f"{MAINE_STATE_FIPS}{m.county_fips}": 0 for m in municipalities} | {
            county: len(groups) for county, groups in county_groups.items()
        }
        for district, groups in district_groups.items():
            district_totals[district] = len(groups)
    else:
        # Each story about Maine, once, at its first publisher's home town.
        credited: dict[str, int] = defaultdict(int)
        order = first_publishers(store)
        for group_id in stories_in_view(store, include_mentioned=include_mentioned):
            if keep_group is not None and group_id not in keep_group:
                continue
            first = order.get(group_id)
            geoid = home_geoid(first[0], gazetteer)[0] if first else None
            if geoid:
                credited[geoid] += 1
        towns = {m.geoid: credited.get(m.geoid, 0) for m in municipalities}
        county_totals: dict[str, int] = defaultdict(int)
        for geoid, value in towns.items():
            county_totals[_county_of(geoid)] += value
        counties = dict(county_totals)
        # A story is credited to one town, which a split town shares with
        # each of its districts.
        for chamber in legislative.CHAMBERS:
            for geoid, value in towns.items():
                for district in in_districts[chamber].get(geoid, ()):
                    district_totals[district] += value

    district_values = {
        chamber: {district: district_totals.get(district, 0) for district in ids}
        for chamber, ids in legislative.district_ids(districts).items()
    }

    return {
        "view": view,
        "include_mentioned": include_mentioned,
        "topic": topic,
        "window": store.get_meta("window"),
        "period": _period(start, end),
        "town_values": towns,
        "county_values": counties,
        "breaks": breaks_for([v for v in towns.values() if v > 0]),
        "county_breaks": breaks_for([v for v in counties.values() if v > 0]),
        "district_values": district_values,
        "district_breaks": {
            chamber: breaks_for([v for v in values.values() if v > 0])
            for chamber, values in district_values.items()
        },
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
    all_scopes: bool = False,
    start: str | None = None,
    end: str | None = None,
    districts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The stories behind one place's count, newest first.

    The place is a town, a county or a legislative district ("H007"); a
    district's stories are those about any of its towns.

    Stories about Maine only, as every count is, unless ``all_scopes``: the
    Network tab can switch national stories on, and then filters this list to
    exactly the stories behind its own count. ``start`` and ``end`` keep the
    stories dated between them, as the map's counts do.
    """
    period = stories_between(store, start, end)
    groups = {group["group_id"]: group for group in store.groups()}
    runs = store.geotag_runs()
    topics = store.story_topics()
    holds = place_test(geoid, districts)
    rows: list[dict[str, Any]] = []

    if view == "about":
        tagged = tags_inside(
            store, holds, include_mentioned=include_mentioned, all_scopes=all_scopes
        )
        for group_id, tag in tagged.items():
            group = groups.get(group_id)
            if group is None or (period is not None and group_id not in period):
                continue
            rows.append(_story_payload(group, runs.get(group_id), tag, topics=topics))
    else:
        credited = published_inside(
            store, holds, include_mentioned=include_mentioned, gazetteer=gazetteer
        )
        for group_id, domain in credited.items():
            group = groups.get(group_id)
            if group is None or (period is not None and group_id not in period):
                continue
            publisher = [m for m in group["members"] if m["domain"] == domain]
            rows.append(_story_payload(group, runs.get(group_id), None, publisher, topics=topics))

    rows.sort(key=lambda row: row["published_at"], reverse=True)
    return {"geoid": geoid, "view": view, "total": len(rows), "stories": rows[:limit]}


def place_test(geoid: str | None, districts: dict[str, Any] | None) -> Callable[[str], bool]:
    """Whether a tagged or home GEOID is inside a town, county or district.

    ``None`` is all of Maine, which holds every place a story is counted at.
    """
    if geoid is None:
        return lambda place: True
    if legislative.DISTRICT_ID.match(geoid):
        if districts is None:
            districts = GeoStore().read_districts()
        towns = {town["geoid"] for town in legislative.towns_by_district(districts).get(geoid, [])}
        return lambda place: place in towns
    if len(geoid) == 5:
        return lambda place: place == geoid or (len(place) == 10 and _county_of(place) == geoid)
    return lambda place: place == geoid


def tags_inside(
    store: NewsStore,
    holds: Callable[[str], bool],
    *,
    include_mentioned: bool,
    all_scopes: bool = False,
) -> dict[str, dict[str, Any]]:
    """The stories about a place, each with its tag there, a main subject
    preferred to a passing mention."""
    maine = maine_story_ids(store)
    by_group: dict[str, dict[str, Any]] = {}
    for tag in store.geotags():
        if tag["role"] != "primary" and not include_mentioned:
            continue
        if tag["group_id"] not in maine and not all_scopes:
            continue
        if not holds(tag["geoid"]):
            continue
        current = by_group.get(tag["group_id"])
        if current is None or (current["role"] == "mentioned" and tag["role"] == "primary"):
            by_group[tag["group_id"]] = tag
    return by_group


def published_inside(
    store: NewsStore,
    holds: Callable[[str], bool],
    *,
    include_mentioned: bool,
    gazetteer: Gazetteer | None = None,
) -> dict[str, str]:
    """The stories published from a place: each story about Maine whose first
    publisher's home town is inside it, with that publisher's domain."""
    order = first_publishers(store)
    credited: dict[str, str] = {}
    for group_id in stories_in_view(store, include_mentioned=include_mentioned):
        first = order.get(group_id)
        if not first:
            continue
        home = home_geoid(first[0], gazetteer)[0]
        if home and holds(home):
            credited[group_id] = first[0]
    return credited


# The change line compares the latest full weeks with as many weeks before
# them: up to four of each, and never fewer than two.
TREND_MAX_WEEKS = 4
TREND_MIN_WEEKS = 2
# Below this many stories across the weeks compared, a rise or fall is a few
# stories either way, and the change line says so instead of giving a percent.
TREND_MIN_STORIES = 20


def window_weeks(start: str, end: str) -> list[dict[str, Any]]:
    """The window's days as Monday-to-Sunday weeks, the first and last cut to
    the window, each with how many of its days the window holds."""
    first, last = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    weeks: list[dict[str, Any]] = []
    monday = first - dt.timedelta(days=first.weekday())
    while monday <= last:
        week_start = max(monday, first)
        week_end = min(monday + dt.timedelta(days=6), last)
        days = (week_end - week_start).days + 1
        weeks.append(
            {
                "start": week_start.isoformat(),
                "end": week_end.isoformat(),
                "days": days,
                "partial": days < 7,
            }
        )
        monday += dt.timedelta(days=7)
    return weeks


def trend_change(weeks: list[dict[str, Any]]) -> dict[str, Any]:
    """The latest full weeks' stories against as many full weeks before them.

    Part weeks are left out: the newest week is the one the window is still
    filling, and counted as it stands it would read as a fall every time.
    ``status`` is ``ok`` with a percent, ``too_short`` when the window does not
    yet hold enough full weeks, or ``too_few`` when there are too few stories
    for a percent to mean anything.

    ``steady`` marks a gap no bigger than weeks of the same news would give by
    chance, taking story counts to vary like a Poisson count: within two
    standard deviations of the difference, 2 * sqrt(recent + before). So 190
    against 201 stories reads as about the same while 2,146 against 2,359,
    the same few percent at ten times the size, reads as the fall it is.
    """
    full = [week["stories"] for week in weeks if not week["partial"]]
    span = min(TREND_MAX_WEEKS, len(full) // 2)
    change: dict[str, Any] = {
        "status": "too_short",
        "weeks": span,
        "recent": None,
        "before": None,
        "percent": None,
        "steady": None,
    }
    if span < TREND_MIN_WEEKS:
        return change
    recent = sum(full[-span:])
    before = sum(full[-2 * span : -span])
    change.update(recent=recent, before=before, status="too_few")
    if recent + before >= TREND_MIN_STORIES:
        change["status"] = "ok"
        change["percent"] = round(100 * (recent - before) / before) if before else None
        change["steady"] = abs(recent - before) <= 2 * math.sqrt(recent + before)
    return change


def trend(
    store: NewsStore,
    geoid: str | None,
    view: View,
    *,
    include_mentioned: bool = False,
    gazetteer: Gazetteer | None = None,
    districts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stories a week across the whole window, for one place or all of Maine.

    Counted by the rules ``stories_for`` lists them by, so the weeks inside a
    date range add up to the count the map shows for it. Always the whole
    window, so a narrowed date range can be seen against the weeks around it.
    """
    holds = place_test(geoid, districts)
    if view == "about":
        matched: Iterable[str] = tags_inside(store, holds, include_mentioned=include_mentioned)
    else:
        matched = published_inside(
            store, holds, include_mentioned=include_mentioned, gazetteer=gazetteer
        )
    weeks = weekly_stories(store, matched)
    return {
        "geoid": geoid,
        "view": view,
        "include_mentioned": include_mentioned,
        "window": store.get_meta("window"),
        "total": sum(week["stories"] for week in weeks),
        "weeks": weeks,
        "change": trend_change(weeks),
    }


def weekly_stories(store: NewsStore, groups: Iterable[str]) -> list[dict[str, Any]]:
    """The window's weeks, each with how many of these story groups fall in it.

    A group's day is its canonical copy's, as everywhere a story is dated.
    """
    group_days = store.group_days()
    per_day = Counter(group_days[group_id] for group_id in groups if group_id in group_days)
    window = store.get_meta("window")
    if window:
        bounds: tuple[str, str] | None = (window["start"], window["end"])
    else:
        bounds = (min(per_day), max(per_day)) if per_day else None
    weeks = window_weeks(*bounds) if bounds else []
    for week in weeks:
        week["stories"] = sum(
            n for day, n in per_day.items() if week["start"] <= day <= week["end"]
        )
    return weeks


def _story_payload(
    group: dict[str, Any],
    run: dict[str, Any] | None,
    tag: dict[str, Any] | None,
    members: list[dict[str, Any]] | None = None,
    *,
    topics: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    canonical = group["canonical"]
    shown = members or group["members"]
    topic = (topics or {}).get(group["group_id"])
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
        "topic": topic["main"] if topic else None,
        "also_topics": topic["also"] if topic else [],
    }


def _period(start: str | None, end: str | None) -> dict[str, str | None] | None:
    return None if start is None and end is None else {"start": start, "end": end}


def summary(store: NewsStore, start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """Pipeline state for the interface's banner and for ``news status``.

    With ``start`` or ``end``, the counts and the breakdown cover only the
    stories dated between them; the review lists stay the window's.
    """
    counts = (
        store.counts()
        if start is None and end is None
        else store.counts_between(start or "0000-00-00", end or "9999-12-31")
    )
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
        "period": _period(start, end),
        "ingested_at": store.get_meta("ingested_at"),
        "counts": counts,
        "outlets": dict(sorted(domains.items(), key=lambda item: -item[1])),
        "uncatalogued_outlets": uncatalogued,
        "unverified_home_towns": unverified,
        "top_unresolved_places": sorted(unresolved.items(), key=lambda item: -item[1])[:25],
        "topics": [{"id": t.id, "label": t.label, "short": t.short} for t in TOPICS],
        "breakdown": story_breakdown(store, start, end),
        "caveat": CAVEAT,
    }


def network(
    store: NewsStore,
    *,
    municipalities: list[Municipality] | None = None,
    county_names: dict[str, str] | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, Any]:
    """The outlet-to-place coverage graph, unfiltered but for ``start`` and ``end``.

    A link joins an outlet to a place it published stories about, broken down
    by tag role, story scope and main topic so the interface can filter on all
    three without another request. ``stories`` counts distinct story groups: an
    outlet that ran the same story twice covered the place once. A story has
    exactly one role per place, one scope and one main topic, so summing link
    rows over any of those never counts a story twice.

    Each link also lists its stories, as indexes into ``story_ids``. Counts
    across links cannot be summed: a story three outlets ran is on three
    links, and a story about two towns is on two. With the indexes, the
    interface counts the union, so every number it shows is distinct stories,
    and the drawer can list exactly the stories behind a count.

    ``outlet_topics`` is what each outlet published, by main topic and scope,
    whether or not a place was tagged. It is counted from the stories rather
    than summed from links, which would count a story about two towns twice.

    Every town is returned, including those no story was tagged to. The
    interface decides whether to draw them; leaving them out here would make a
    news desert indistinguishable from a town that was never in the data.

    ``start`` and ``end`` build the whole graph from the stories dated between
    them, every count with it, as if the window were those days. An outlet
    that published nothing on them is left out, as it would be from a window.
    """
    period = stories_between(store, start, end)
    if municipalities is None:
        municipalities = GeoStore().read_municipalities()
    if county_names is None:
        county_names = {c.geoid: c.full_name for c in GeoStore().read_counties()}
    gazetteer = Gazetteer(municipalities)
    town_names = display_names(municipalities)

    members_by_group: dict[str, set[str]] = defaultdict(set)
    copies: dict[str, int] = defaultdict(int)
    for group in store.groups():
        if period is not None and group["group_id"] not in period:
            continue
        for member in group["members"]:
            members_by_group[group["group_id"]].add(member["domain"])
            copies[member["domain"]] += 1
    runs = {
        group_id: run
        for group_id, run in store.geotag_runs().items()
        if period is None or group_id in period
    }
    scopes = {gid: run["scope"] for gid, run in runs.items()}
    main_topic = {gid: entry["main"] for gid, entry in store.story_topics().items()}

    def topic_of(group_id: str) -> str:
        return main_topic.get(group_id) or UNCLASSIFIED

    # (outlet, place, role, scope, topic) -> distinct groups
    link_groups: dict[tuple[str, str, str, str, str], set[str]] = defaultdict(set)
    # Same, rolled up to the subject county. Counted from the stories rather
    # than summed from town links: a story about Bangor and Brewer is one
    # Penobscot story, not two.
    county_groups: dict[tuple[str, str, str, str, str], set[str]] = defaultdict(set)
    place_groups: dict[str, set[str]] = defaultdict(set)
    outlet_groups: dict[str, set[str]] = defaultdict(set)
    for tag in store.geotags():
        if period is not None and tag["group_id"] not in period:
            continue
        scope = scopes.get(tag["group_id"]) or "unknown"
        topic = topic_of(tag["group_id"])
        place_groups[tag["geoid"]].add(tag["group_id"])
        for domain in members_by_group.get(tag["group_id"], ()):
            link_groups[(domain, tag["geoid"], tag["role"], scope, topic)].add(tag["group_id"])
            county = _county_of(tag["geoid"])
            county_groups[(domain, county, tag["role"], scope, topic)].add(tag["group_id"])
            outlet_groups[domain].add(tag["group_id"])

    # (outlet, topic, scope) -> stories, over every geotagged story the outlet ran.
    outlet_topic_groups: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    # topic -> scope -> stories. A story has one scope, so summing scopes is exact.
    topic_scopes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for group_id, run in runs.items():
        if run["status"] != "ok":
            continue
        topic, scope = topic_of(group_id), run["scope"] or "unknown"
        topic_scopes[topic][scope] += 1
        for domain in members_by_group.get(group_id, ()):
            outlet_topic_groups[(domain, topic, scope)].add(group_id)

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

    outlet_index = {outlet["domain"]: i for i, outlet in enumerate(outlets)}
    publishers = first_publishers(store)

    places = [
        {
            "id": f"p:{m.geoid}",
            "geoid": m.geoid,
            "name": town_names[m.geoid],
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

    story_ids = sorted({g for groups in link_groups.values() for g in groups})
    index_of = {group_id: i for i, group_id in enumerate(story_ids)}

    links = [
        {
            "source": f"o:{domain}",
            "target": f"p:{geoid}",
            "role": role,
            "scope": scope,
            "topic": topic,
            "stories": len(groups),
            "groups": sorted(index_of[g] for g in groups),
        }
        for (domain, geoid, role, scope, topic), groups in sorted(link_groups.items())
    ]

    def topic_entry(topic_id: str, label: str, short: str, covers: str) -> dict[str, Any]:
        by_scope = dict(sorted(topic_scopes.get(topic_id, {}).items()))
        return {
            "id": topic_id,
            "label": label,
            "short": short,
            "covers": covers,
            "stories": sum(by_scope.values()),
            "by_scope": by_scope,
        }

    topics = [topic_entry(t.id, t.label, t.short, t.covers) for t in TOPICS]
    if topic_scopes.get(UNCLASSIFIED):
        topics.append(
            topic_entry(
                UNCLASSIFIED,
                "Not yet classified",
                "Unclassified",
                "geotagged before topics were added",
            )
        )

    return {
        "window": store.get_meta("window"),
        "period": _period(start, end),
        "outlets": outlets,
        "places": places,
        "links": links,
        "county_links": [
            {
                "source": f"o:{domain}",
                "county_geoid": county,
                "role": role,
                "scope": scope,
                "topic": topic,
                "stories": len(groups),
                "groups": sorted(index_of[g] for g in groups),
            }
            for (domain, county, role, scope, topic), groups in sorted(county_groups.items())
        ],
        "story_ids": story_ids,
        # Per story, its outlets as indexes into ``outlets``, first publisher
        # first: the flow view credits a story to one newsroom this way.
        "story_outlets": [
            [outlet_index[d] for d in publishers.get(group_id, []) if d in outlet_index]
            for group_id in story_ids
        ],
        "topics": topics,
        "outlet_topics": [
            {"source": f"o:{domain}", "topic": topic, "scope": scope, "stories": len(groups)}
            for (domain, topic, scope), groups in sorted(outlet_topic_groups.items())
        ],
        "breakdown": story_breakdown(store, start, end),
        "tagged_groups": sum(1 for run in runs.values() if run["status"] == "ok"),
        "total_groups": store.counts()["groups"] if period is None else len(period),
        "caveat": CAVEAT,
    }
