"""Fetches over the news window: the stories behind the News map and Network tab.

The registry fetches in :mod:`src.query.fetches` answer "who covers this town,
formally" from reviewed outlet records. These answer a different question from
a different source: what Media Cloud's Maine outlets actually published in the
ingested window, as Claude geotagged and classified it. Numbers here are the
same numbers the map and the network show, computed by the same functions, so
an answer never disagrees with the picture next to it.

Each fetch returns ``(rows, note, map_spec)``. ``note`` keeps the contract of
the registry fetches - it tells the model when a result is empty or cut short
and what that means. ``map_spec`` is built here, from counts, never by the
model, so a map drawn beside an answer is always the measured one.

A town with no story here had none in Media Cloud's index in the window. That is a
measurement of the index, not of Maine, and every note that reports a zero
says so.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Literal

from src.geo import Gazetteer, GeoStore
from src.geo import districts as legislative
from src.geo.gazetteer import COUNTY_NAME_TO_FIPS, MAINE_COUNTIES, display_names, normalize
from src.geo.schemas import Municipality
from src.news import compare
from src.news import query as news_query
from src.news.compare import Part, Region
from src.news.store import DEFAULT_NEWS_DB, NewsStore
from src.prompts.topic_prompts import TOPICS
from src.query.fetches import MAX_ROWS
from src.query.schemas import (
    CompareChart,
    CompareRegion,
    Comparison,
    MapLayer,
    MapLegend,
    MapRegion,
    MapRenderer,
    MapSpec,
)
from src.utils.config import MAINE_STATE_FIPS, settings

Rows = list[dict[str, Any]]
NewsFetchResult = tuple[Rows, str | None, MapSpec | None]

MAINE_SCOPES = tuple(sorted(news_query.MAINE_SCOPES))
# Places with few or no residents. Left out of rankings unless asked for, so a
# list of towns without a story is not padded with empty woodland.
SPARSE_TYPES = ("unorganized", "gore")

TOPIC_BY_ID = {topic.id: topic for topic in TOPICS}

TOPIC_HELP = "; ".join(f"{t.id} = {t.label}" for t in TOPICS)


class NewsUnavailableError(Exception):
    """No news window has been ingested on this machine."""


def open_news_store() -> NewsStore:
    path = settings.news_db_path or DEFAULT_NEWS_DB
    if not path.exists():
        raise NewsUnavailableError(
            "No news window has been ingested. Run `python main.py news run`, then `news geotag`."
        )
    return NewsStore(path)


def _municipalities() -> list[Municipality]:
    return GeoStore().read_municipalities()


def _county_name(fips: str) -> str:
    return f"{MAINE_COUNTIES.get(fips, fips)} County"


def _window_dates(store: NewsStore) -> tuple[str, str] | None:
    from datetime import date

    window = store.get_meta("window") or {}
    if not window:
        return None
    start, end = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
    return f"{start:%b} {start.day}", f"{end:%b} {end.day}, {end.year}"


def _window_label(store: NewsStore) -> str:
    """For the end of a sentence: "between Sep 30 and Oct 6, 2026"."""
    dates = _window_dates(store)
    return f"between {dates[0]} and {dates[1]}" if dates else "in the ingested window"


def _window_title(store: NewsStore) -> str:
    dates = _window_dates(store)
    return f"{dates[0]} to {dates[1]}" if dates else "ingested window"


def resolve_topic(value: str | None) -> tuple[str | None, str | None]:
    """(topic id, note). Accepts an id, a label, a short label, or a clear part of one."""
    if not value:
        return None, None
    wanted = value.strip().lower()
    for topic in TOPICS:
        if wanted in (topic.id, topic.label.lower(), topic.short.lower()):
            return topic.id, None
    loose = [
        topic
        for topic in TOPICS
        if wanted in topic.label.lower()
        or wanted in topic.short.lower()
        or wanted in topic.covers.lower()
    ]
    if len(loose) == 1:
        return loose[0].id, None
    return None, f"Unknown topic {value!r}. Use one of: {TOPIC_HELP}."


def _shown_name(gazetteer: Gazetteer, town: Municipality) -> str:
    """A town's display name: bare, unless another subdivision shares it."""
    return town.full_name if normalize(town.name) in gazetteer.ambiguous_keys else town.name


def resolve_place(gazetteer: Gazetteer, name: str) -> tuple[str | None, str, str | None]:
    """(GEOID, display name, note) for a Maine town, plantation, township or county."""
    raw = name.strip()
    bare = re.sub(r"\s+county$", "", raw, flags=re.I).strip()
    fips = COUNTY_NAME_TO_FIPS.get(bare.lower())
    if fips and (raw.lower().endswith("county") or gazetteer.resolve(raw).geoid is None):
        return f"{MAINE_STATE_FIPS}{fips}", _county_name(fips), None
    match = gazetteer.resolve(raw)
    if match.geoid is None:
        return None, raw, match.note or f"No Maine town or county called {raw!r}."
    town = gazetteer.get(match.geoid)
    return match.geoid, (_shown_name(gazetteer, town) if town else raw), None


def resolve_county(name: str) -> tuple[str | None, str, str | None]:
    """(county GEOID, display name, note): "Washington" here means the county."""
    bare = re.sub(r"\s+county$", "", name.strip(), flags=re.I).strip().lower()
    fips = COUNTY_NAME_TO_FIPS.get(bare)
    if fips is None:
        counties = ", ".join(sorted(MAINE_COUNTIES.values()))
        return None, name, f"{name!r} is not a Maine county. Counties: {counties}."
    return f"{MAINE_STATE_FIPS}{fips}", _county_name(fips), None


# Fetch arguments that name the place a question is about.
_TOWN_ARGUMENTS = ("place", "municipality")
_COUNTY_ARGUMENTS = ("county",)


def place_focus(arguments_list: list[dict[str, Any]]) -> list[str]:
    """GEOIDs of the places a set of fetches was asked about, in first-asked order.

    Read from the fetch arguments, never from the model's prose, so the map
    zooms only where a fetch was actually scoped. A statewide question names no
    place and gets an empty list, which leaves the map on all of Maine. Names
    that resolve to nothing are skipped: the fetch's own note already says so.
    """
    focus: list[str] = []
    gazetteer: Gazetteer | None = None
    districts: dict[str, Any] | None = None
    for arguments in arguments_list:
        # A comparison names its places inside its regions; all of Maine is
        # left out, so the map frames the places rather than the state.
        for region in arguments.get("regions") or []:
            names = region.get("places") if isinstance(region, dict) else None
            for name in names or []:
                if not isinstance(name, str) or not name.strip():
                    continue
                gazetteer = gazetteer or Gazetteer(_municipalities())
                if districts is None:
                    districts = GeoStore().read_districts() or {}
                part, _ = resolve_region_part(gazetteer, name, districts)
                if part and part.geoid and part.geoid not in focus:
                    focus.append(part.geoid)
        for key in (*_TOWN_ARGUMENTS, *_COUNTY_ARGUMENTS):
            name = arguments.get(key)
            if not isinstance(name, str) or not name.strip():
                continue
            if key in _COUNTY_ARGUMENTS:
                geoid, _, _ = resolve_county(name)
            else:
                gazetteer = gazetteer or Gazetteer(_municipalities())
                geoid, _, _ = resolve_place(gazetteer, name)
            if geoid and geoid not in focus:
                focus.append(geoid)
    return focus


def focus_places(arguments_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The places an answer is about, named, each with its story count.

    The count is the News map's: distinct stories mainly about the place in
    the window, so a chip beside an answer agrees with the map it points at.
    It is left empty when there is no news window to count from.
    """
    geoids = place_focus(arguments_list)
    if not geoids:
        return []
    munis = _municipalities()
    names = display_names(munis)
    districts = GeoStore().read_districts()
    for chamber in legislative.CHAMBERS:
        for row in (districts or {}).get("chambers", {}).get(chamber, []):
            names[row["id"]] = row["name"]
    counts: dict[str, int] = {}
    try:
        cov = news_query.coverage(
            open_news_store(), "about", municipalities=munis, districts=districts
        )
        counts = {**cov["town_values"], **cov["county_values"]}
        for chamber_values in cov["district_values"].values():
            counts |= chamber_values
    except NewsUnavailableError:
        pass
    return [
        {
            "geoid": geoid,
            "name": names.get(geoid) or _county_name(geoid[2:]),
            "stories": counts.get(geoid) if counts else None,
        }
        for geoid in geoids
    ]


def _choropleth(
    title: str,
    town_values: dict[str, int],
    county_values: dict[str, int],
    zero_label: str,
    zero_style: Literal["alert", "quiet"] = "quiet",
) -> MapSpec | None:
    if not any(town_values.values()):
        return None
    return MapSpec(
        status="ready",
        kind="choropleth",
        title=title,
        layer=MapLayer(
            mode="value_join",
            values={k: float(v) for k, v in town_values.items()},
            county_values={k: float(v) for k, v in county_values.items()},
        ),
        renderer=MapRenderer(
            type="class_breaks",
            breaks=[
                float(b) for b in news_query.breaks_for([v for v in town_values.values() if v])
            ],
            county_breaks=[
                float(b) for b in news_query.breaks_for([v for v in county_values.values() if v])
            ],
            zero_style=zero_style,
        ),
        legend=MapLegend(title=title, zero_label=zero_label, complete=True),
    )


# --- fetches -----------------------------------------------------------------


def news_window_summary(store: NewsStore) -> NewsFetchResult:
    """What the window holds: dates, counts, and how stories split by topic."""
    counts = store.counts()
    topics = store.story_topics()
    munis = _municipalities()
    cov = news_query.coverage(store, "about", municipalities=munis)
    covered = sum(1 for v in cov["town_values"].values() if v)

    rows: Rows = [
        {"measure": "Window", "value": _window_title(store)},
        {"measure": "Stories Media Cloud indexed (every outlet copy)", "value": counts["stories"]},
        {"measure": "Distinct stories after merging copies", "value": counts["groups"]},
        {"measure": "Outlets", "value": counts["outlets"]},
        {"measure": "Stories Claude read and tagged", "value": counts["geotag_runs"].get("ok", 0)},
        # What those stories are about, in the groups the News map panel shows;
        # only the first is on the map and counted anywhere by place.
        *(
            {"measure": f"{row['label']} ({row['note']})", "value": row["stories"]}
            for row in news_query.story_breakdown(store)
        ),
        {"measure": "Stories classified by topic", "value": len(topics)},
        {"measure": "Towns with at least one story about them", "value": covered},
        {"measure": "Towns with no story about them", "value": len(munis) - covered},
    ]
    # Stories about a Maine place, by main topic: what the Network tab counts.
    in_view = news_query.stories_in_view(store)
    by_topic = Counter(entry["main"] for gid, entry in topics.items() if gid in in_view)
    for topic in TOPICS:
        rows.append(
            {
                "measure": f"Maine stories mainly about {topic.label}",
                "value": by_topic.get(topic.id, 0),
            }
        )
    return rows, None, None


def news_stories(
    store: NewsStore,
    *,
    place: str | None = None,
    topic: str | None = None,
    outlet: str | None = None,
    keyword: str | None = None,
    include_mentions: bool = False,
    limit: int = 40,
) -> NewsFetchResult:
    """Stories in the window, newest first, filtered by any mix of the arguments."""
    topic_id, note = resolve_topic(topic)
    if note:
        return [], note, None
    munis = _municipalities()
    gazetteer = Gazetteer(munis)
    names = display_names(munis)

    place_geoid: str | None = None
    place_name = ""
    if place:
        place_geoid, place_name, note = resolve_place(gazetteer, place)
        if note:
            return [], note, None

    topics = store.story_topics()
    runs = store.geotag_runs()
    maine = news_query.maine_story_ids(store)
    tags_by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tag in store.geotags():
        tags_by_group[tag["group_id"]].append(tag)

    def place_hit(tag: dict[str, Any]) -> bool:
        if place_geoid is None:
            return False
        if tag["role"] != "primary" and not include_mentions:
            return False
        geoid = tag["geoid"]
        return geoid == place_geoid or (len(place_geoid) == 5 and geoid[:5] == place_geoid)

    rows: Rows = []
    for group in store.groups():
        group_id = group["group_id"]
        canonical = group["canonical"]
        entry = topics.get(group_id, {"main": None, "also": []})
        domains = sorted({m["domain"] for m in group["members"]})
        if topic_id and entry["main"] != topic_id:
            continue
        if outlet and not any(outlet.lower() in d for d in domains):
            continue
        if keyword and keyword.lower() not in canonical["title"].lower():
            continue
        tags = tags_by_group.get(group_id, [])
        hit = None
        if place_geoid:
            # A place's stories are its stories about Maine, as the map counts
            # them; a national story that names the town is not one of them.
            if group_id not in maine:
                continue
            hits = [t for t in tags if place_hit(t)]
            if not hits:
                continue
            hit = min(hits, key=lambda t: t["role"] != "primary")
        primary = [
            names.get(t["geoid"]) or _county_name(t["geoid"][2:])
            for t in tags
            if t["role"] == "primary"
        ]
        row: dict[str, Any] = {
            "published": canonical["published_at"][:10],
            "title": canonical["title"],
            "outlets": ", ".join(domains),
            "topic": TOPIC_BY_ID[entry["main"]].label if entry["main"] in TOPIC_BY_ID else "",
            "also_about": ", ".join(
                TOPIC_BY_ID[t].short for t in entry["also"] if t in TOPIC_BY_ID
            ),
            "places": ", ".join(primary[:4]) + (" …" if len(primary) > 4 else ""),
            "scope": (runs.get(group_id) or {}).get("scope") or "",
            "url": canonical["url"],
        }
        if hit is not None:
            row["role"] = "main subject" if hit["role"] == "primary" else "mentioned"
            row["evidence"] = hit["evidence"] or ""
        rows.append(row)

    rows.sort(key=lambda r: r["published"], reverse=True)
    total = len(rows)
    limit = max(1, min(limit, MAX_ROWS))
    filters = ", ".join(
        part
        for part in (
            f"about {place_name}" if place_geoid else "",
            f"mainly about {TOPIC_BY_ID[topic_id].label}" if topic_id else "",
            f"from outlets matching {outlet!r}" if outlet else "",
            f"with {keyword!r} in the headline" if keyword else "",
        )
        if part
    )
    window = _window_label(store)
    if total == 0:
        note = (
            f"No story {filters or 'matched'} {window}. Every story Media Cloud indexed "
            "from Maine outlets in the window was checked, so this is a finding about that "
            "index for this period, not about all Maine news."
        )
    elif total > limit:
        note = f"{total} stories {filters} {window}; showing the newest {limit}."
    else:
        note = f"{total} stories {filters} {window}." if filters else None
    return rows[:limit], note, None


def news_place_ranking(
    store: NewsStore,
    *,
    order: str = "most",
    topic: str | None = None,
    county: str | None = None,
    include_mentions: bool = False,
    include_sparse: bool = False,
    limit: int = 25,
) -> NewsFetchResult:
    """Towns by how many stories were mainly about them: most covered, or none."""
    topic_id, note = resolve_topic(topic)
    if note:
        return [], note, None
    munis = _municipalities()
    county_geoid: str | None = None
    county_label = ""
    if county:
        county_geoid, county_label, note = resolve_county(county)
        if note:
            return [], note, None

    shown = display_names(munis)
    cov = news_query.coverage(
        store, "about", include_mentioned=include_mentions, municipalities=munis, topic=topic_id
    )
    mentions = (
        news_query.coverage(
            store, "about", include_mentioned=True, municipalities=munis, topic=topic_id
        )
        if not include_mentions
        else cov
    )
    topics = store.story_topics()
    groups_by_town: dict[str, set[str]] = defaultdict(set)
    for tag in store.geotags():
        if tag["role"] == "primary" or include_mentions:
            groups_by_town[tag["geoid"]].add(tag["group_id"])
    outlets_by_group = {g["group_id"]: {m["domain"] for m in g["members"]} for g in store.groups()}

    pool = [
        m
        for m in munis
        if (include_sparse or m.muni_type.value not in SPARSE_TYPES)
        and (county_geoid is None or f"{MAINE_STATE_FIPS}{m.county_fips}" == county_geoid)
    ]
    window = _window_label(store)
    what = f"mainly about {TOPIC_BY_ID[topic_id].label}" if topic_id else ""

    def row_for(m: Municipality) -> dict[str, Any]:
        groups = groups_by_town.get(m.geoid, set())
        if topic_id:
            groups = {g for g in groups if (topics.get(g) or {}).get("main") == topic_id}
        top = Counter(
            TOPIC_BY_ID[topics[g]["main"]].short
            for g in groups
            if g in topics and topics[g]["main"] in TOPIC_BY_ID
        ).most_common(3)
        outlets = {d for g in groups for d in outlets_by_group.get(g, ())}
        row: dict[str, Any] = {
            "place": shown[m.geoid],
            "county": _county_name(m.county_fips),
            "stories": int(cov["town_values"].get(m.geoid, 0)),
            "outlets": len(outlets),
        }
        if not topic_id:
            row["main_topics"] = ", ".join(f"{name} {n}" for name, n in top)
        if not include_mentions:
            row["also_mentioned_in"] = int(mentions["town_values"].get(m.geoid, 0)) - row["stories"]
        return row

    limit = max(1, min(limit, MAX_ROWS))
    if order == "none":
        zero = sorted(
            (m for m in pool if not cov["town_values"].get(m.geoid)),
            key=lambda m: (_county_name(m.county_fips), m.full_name),
        )
        rows = [row_for(m) for m in zero[:limit]]
        note = (
            f"{len(zero)} of {len(pool)} places"
            + (f" in {county_label}" if county_geoid else "")
            + f" had no story {what or 'mainly about them'} {window}"
            + ("" if include_sparse else " (unorganized territories and gores left out)")
            + (f"; showing {len(rows)}, by county" if len(zero) > len(rows) else "")
            + ". This counts Media Cloud's index of Maine outlets, which misses many small "
            "weeklies, so it is not a list of news deserts."
        )
    else:
        ranked = sorted(
            (m for m in pool if cov["town_values"].get(m.geoid)),
            key=lambda m: (-cov["town_values"][m.geoid], m.full_name),
        )
        rows = [row_for(m) for m in ranked[:limit]]
        note = (
            f"{len(ranked)} places"
            + (f" in {county_label}" if county_geoid else "")
            + f" had at least one story {what or 'mainly about them'} {window}"
            + (f"; showing the top {len(rows)}" if len(ranked) > len(rows) else "")
            + "."
        )

    # The map draws what the answer is about, not the whole window again: a
    # top-N answer colours its N towns and leaves the rest quiet, and an answer
    # about empty places draws them to stand out.
    topic_part = f": {TOPIC_BY_ID[topic_id].label}" if topic_id else ""
    title = "Stories mainly about each town" + topic_part
    town_values = {k: int(v) for k, v in cov["town_values"].items()}
    zero_label = "no story in the indexed outlets"
    zero_style: Literal["alert", "quiet"] = "quiet"
    if order == "none":
        zero_style = "alert"
        zero_label = f"no story {what or 'mainly about it'}"
    else:
        shown_ids = {m.geoid for m in ranked[:limit]}
        town_values = {k: (v if k in shown_ids else 0) for k, v in town_values.items()}
        if len(ranked) > len(rows):
            where = f" in {county_label}" if county_geoid else ""
            title = f"Top {len(rows)} towns{where} by stories mainly about them" + topic_part
            zero_label = f"not in the top {len(rows)}"
        elif county_geoid:
            zero_label = f"outside {county_label}, or no story"
    spec = _choropleth(
        f"{title}, {_window_title(store)}",
        town_values,
        {k: int(v) for k, v in cov["county_values"].items()},
        zero_label,
        zero_style,
    )
    return rows, note, spec


def news_outlet_topics(
    store: NewsStore,
    *,
    outlet: str | None = None,
    include_out_of_state: bool = False,
) -> NewsFetchResult:
    """What each outlet covered, by main topic; one outlet in detail when named."""
    runs = store.geotag_runs()
    topics = store.story_topics()
    scopes = None if include_out_of_state else set(MAINE_SCOPES)
    # By default, stories about a Maine place: the same stories the Network
    # tab's Topics view and outlet counts use, so the numbers agree.
    in_view = news_query.stories_in_view(store)
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    groups_by_outlet: dict[str, set[str]] = defaultdict(set)
    for group in store.groups():
        group_id = group["group_id"]
        run = runs.get(group_id)
        entry = topics.get(group_id)
        if run is None or entry is None or entry["main"] not in TOPIC_BY_ID:
            continue
        if scopes is not None and group_id not in in_view:
            continue
        for domain in {m["domain"] for m in group["members"]}:
            counts[domain][entry["main"]] += 1
            groups_by_outlet[domain].add(group_id)

    scope_text = "all stories" if include_out_of_state else "stories about a Maine place"
    window = _window_label(store)
    if outlet:
        matches = sorted(d for d in counts if outlet.lower() in d)
        if not matches:
            known = ", ".join(sorted(counts))
            return [], f"No outlet matching {outlet!r} in the window. Outlets: {known}.", None
        rows: Rows = []
        for domain in matches:
            total = sum(counts[domain].values())
            for topic_id, n in counts[domain].most_common():
                rows.append(
                    {
                        "outlet": domain,
                        "topic": TOPIC_BY_ID[topic_id].label,
                        "stories": n,
                        "share": f"{round(100 * n / total)}%",
                    }
                )
        # Where those stories were about, as the map.
        wanted = set().union(*(groups_by_outlet[d] for d in matches))
        town_groups: dict[str, set[str]] = defaultdict(set)
        county_groups: dict[str, set[str]] = defaultdict(set)
        for tag in store.geotags():
            if tag["role"] != "primary" or tag["group_id"] not in wanted:
                continue
            if len(tag["geoid"]) == 10:
                town_groups[tag["geoid"]].add(tag["group_id"])
            county_groups[tag["geoid"][:5]].add(tag["group_id"])
        munis = _municipalities()
        spec = _choropleth(
            f"Places {', '.join(matches)} wrote about, {_window_title(store)}",
            {m.geoid: len(town_groups.get(m.geoid, ())) for m in munis},
            {
                f"{MAINE_STATE_FIPS}{m.county_fips}": len(
                    county_groups.get(f"{MAINE_STATE_FIPS}{m.county_fips}", ())
                )
                for m in munis
            },
            "no story from this outlet",
        )
        note = f"Main topic of {scope_text} each outlet published {window}."
        return rows, note, spec

    rows = []
    for domain, topic_counts in sorted(counts.items(), key=lambda kv: -sum(kv[1].values())):
        total = sum(topic_counts.values())
        row: dict[str, Any] = {"outlet": domain, "stories": total}
        for topic in TOPICS:
            row[topic.short] = topic_counts.get(topic.id, 0)
        rows.append(row)
    note = (
        f"Main topic of {scope_text} each outlet published {window}; each story counts "
        "once per outlet that ran it."
    )
    return rows, note, None


def _desert_categories(value: str | None) -> tuple[set[str] | None, str | None]:
    """(category ids, note) for a category the model named; None means all."""
    from src.news.deserts import CATEGORIES, DESERTS

    if not value:
        return None, None
    wanted = value.strip().lower().replace("'", "").replace("\u2019", "")
    if wanted in ("desert", "deserts", "any desert"):
        return set(DESERTS), None
    for c in CATEGORIES:
        if wanted in (c.id, c.id.replace("_", " "), c.label.lower().replace("'", "")):
            return {c.id}, None
    names = ", ".join(c.label.lower() for c in CATEGORIES)
    return None, f"Unknown category {value!r}. Use one of: {names}, or 'desert' for both."


def news_desert_status(
    store: NewsStore,
    *,
    county: str | None = None,
    category: str | None = None,
    limit: int = 40,
) -> NewsFetchResult:
    """Places by their category on the desert map, by the same rule the map uses."""
    from src.news import deserts

    wanted, note = _desert_categories(category)
    if note:
        return [], note, None
    county_geoid: str | None = None
    county_label = ""
    if county:
        county_geoid, county_label, note = resolve_county(county)
        if note:
            return [], note, None

    munis = _municipalities()
    shown = display_names(munis)
    result = deserts.deserts(store, municipalities=munis)
    labels = {c["id"]: c["label"] for c in result["categories"]}
    order = {c["id"]: i for i, c in enumerate(result["categories"])}
    pool = [
        m
        for m in munis
        if county_geoid is None or f"{MAINE_STATE_FIPS}{m.county_fips}" == county_geoid
    ]

    minimum = result["rule"]["covered_minimum"]
    rule = (
        f"Covered means at least {minimum} {'story' if minimum == 1 else 'stories'} mainly "
        "about the place's local government or schools in the window (about one a month)"
    )
    window = _window_label(store)
    provisional = (
        f" Provisional: the window has {result['days']} of the {result['full_window_days']} "
        "days the categories are meant to rest on."
        if result["provisional"]
        else ""
    )
    where = f" in {county_label}" if county_geoid else ""

    if wanted is None:
        rows: Rows = []
        for c in result["categories"]:
            places = [m for m in pool if result["places"][m.geoid]["category"] == c["id"]]
            people = [result["places"][m.geoid]["population"] or 0 for m in places]
            rows.append(
                {
                    "category": c["label"],
                    "places": len(places),
                    "residents": sum(people) if result["population_source"] else None,
                    "meaning": c["description"],
                }
            )
        note = f"Desert categories{where}, {window}. {rule}.{provisional} {deserts.CAVEAT}"
        return rows, note, None

    chosen = sorted(
        (m for m in pool if result["places"][m.geoid]["category"] in wanted),
        key=lambda m: (
            order[result["places"][m.geoid]["category"]],
            -(result["places"][m.geoid]["population"] or 0),
            m.full_name,
        ),
    )
    limit = max(1, min(limit, MAX_ROWS))
    rows = []
    for m in chosen[:limit]:
        place = result["places"][m.geoid]
        rows.append(
            {
                "place": shown[m.geoid],
                "county": _county_name(m.county_fips),
                "category": labels[place["category"]],
                "stories": place["stories"],
                "civic_stories": place["civic"],
                "population": place["population"],
            }
        )
    named = " or ".join(sorted(labels[i].lower() for i in wanted))
    noun = "place" if len(chosen) == 1 else "places"
    verb = "is" if len(chosen) == 1 else "are"
    note = (
        f"{len(chosen)} {noun}{where} {verb} {named}, {window}"
        + (f"; showing the {len(rows)} largest" if len(chosen) > len(rows) else "")
        + f". {rule}.{provisional} {deserts.CAVEAT}"
    )
    return rows, note, None


# --- comparisons ---------------------------------------------------------------

# Names that mean the whole state, for a place compared against all of Maine.
_STATE_NAMES = frozenset(
    {"maine", "all of maine", "the state", "statewide", "state of maine", "the whole state"}
)
_DISTRICT_NAME = re.compile(
    r"^(?:maine\s+)?(?P<chamber>house|senate|hd|sd|h|s)\.?\s*(?:district|dist\.?)?\s*"
    r"(?:no\.?|number|#)?\s*(?P<number>\d{1,3})$",
    re.I,
)
# Everywhere in Maine outside the comparison's other places.
_REST_NAMES = frozenset(
    {
        "rest of maine",
        "the rest of maine",
        "rest of the state",
        "the rest of the state",
        "everywhere else",
        "everywhere else in maine",
        "elsewhere in maine",
    }
)
_BARE_DISTRICT = re.compile(r"^(?:district|dist\.?)\s*(?:no\.?|number|#)?\s*\d{1,3}$", re.I)

CompareFetchResult = tuple[Rows, str | None, MapSpec | None, Comparison | None]


def resolve_region_part(
    gazetteer: Gazetteer, name: str, districts: dict[str, Any] | None
) -> tuple[Part | None, str | None]:
    """(part, note) for a town, county, House or Senate district, or all of Maine."""
    raw = name.strip()
    lowered = re.sub(r"\s+", " ", raw.lower())
    if lowered in _STATE_NAMES:
        return Part(None, "All of Maine", "state"), None
    if lowered in _REST_NAMES:
        return Part(None, "Rest of Maine", "rest"), None
    match = _DISTRICT_NAME.match(lowered)
    if match:
        chamber: Literal["house", "senate"] = "house" if match["chamber"][0] == "h" else "senate"
        rows = {row["id"]: row for row in (districts or {}).get("chambers", {}).get(chamber, [])}
        if not rows:
            return None, "Legislative districts have not been loaded on this machine."
        district = legislative.district_id(chamber, int(match["number"]))
        if district not in rows:
            return None, (
                f"There is no {chamber.title()} District {int(match['number'])}: the "
                f"{chamber.title()} has {len(rows)} districts."
            )
        return Part(district, rows[district]["name"], chamber), None
    if _BARE_DISTRICT.match(lowered):
        return None, f"{raw!r} could be a House or a Senate district; say which."
    geoid, shown, note = resolve_place(gazetteer, raw)
    if geoid is None:
        return None, note
    return Part(geoid, shown, "county" if len(geoid) == 5 else "town"), None


def _comparison_regions(
    regions: list[dict[str, Any]], gazetteer: Gazetteer, districts: dict[str, Any] | None
) -> tuple[list[Region], list[str]]:
    """The regions a question named, keyed in its order, and what could not be read.

    Keys run r1 to r4 so a region keeps its colour wherever it is drawn. All of
    Maine, or the rest of it, is the baseline, keyed "maine", and is never one
    of the numbered colours.
    """
    built: list[Region] = []
    problems: list[str] = []
    number = 0
    for index, region in enumerate(regions, 1):
        names = [n for n in region.get("places") or [] if isinstance(n, str) and n.strip()]
        if not names:
            problems.append(f"Region {index} names no place.")
            continue
        if len(names) > compare.MAX_PARTS:
            problems.append(f"Region {index} has more than {compare.MAX_PARTS} places.")
            continue
        parts: list[Part] = []
        for name in names:
            part, why = resolve_region_part(gazetteer, name, districts)
            if part is None:
                problems.append(why or f"Could not read {name!r}.")
            elif part not in parts:
                parts.append(part)
        if not parts:
            continue
        label = (region.get("name") or "").strip()
        baseline = next((part for part in parts if part.kind in ("state", "rest")), None)
        if baseline is not None:
            built.append(Region("maine", label or baseline.name, (baseline,)))
            continue
        number += 1
        if not label:
            label = parts[0].name if len(parts) == 1 else " + ".join(p.name for p in parts)
        built.append(Region(f"r{number}", label, tuple(parts)))
    if sum(region.key == "maine" for region in built) > 1:
        problems.append("All of Maine, or the rest of it, can be one region only once.")
    return built, problems


def _joined(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _region_map(
    regions: list[Region],
    title: str,
    municipalities: list[Municipality],
    districts: dict[str, Any] | None,
) -> MapSpec | None:
    """One map, each region in its own colour; None when nothing can be drawn.

    The most specific part wins a town: a town compared with its own county
    keeps its own colour, and the county takes the towns around it.
    """
    towns: dict[str, str] = {}
    counties: dict[str, str] = {}
    by_chamber: dict[Literal["house", "senate"], dict[str, str]] = {"house": {}, "senate": {}}
    for kinds in (("town",), ("house", "senate"), ("county",)):
        for region in regions:
            for part in region.parts:
                if part.kind not in kinds or part.geoid is None:
                    continue
                if part.kind == "county":
                    counties.setdefault(part.geoid, region.key)
                elif part.kind in ("house", "senate"):
                    by_chamber["house" if part.kind == "house" else "senate"].setdefault(
                        part.geoid, region.key
                    )
                for geoid in compare.town_weights(part, municipalities, districts):
                    towns.setdefault(geoid, region.key)
    if not towns:
        return None

    units = {
        part.kind
        for region in regions
        for part in region.parts
        if part.kind not in ("state", "rest")
    }
    level: Literal["town", "county", "house", "senate"] = "town"
    if units == {"county"}:
        level = "county"
    elif units == {"house"}:
        level = "house"
    elif units == {"senate"}:
        level = "senate"

    drawn = [region for region in regions if region.key != "maine"]
    return MapSpec(
        status="ready",
        kind="choropleth",
        title=title,
        layer=MapLayer(
            mode="value_join",
            categories=towns,
            county_categories=counties or None,
            district_categories={c: ids for c, ids in by_chamber.items() if ids} or None,
        ),
        renderer=MapRenderer(type="regions"),
        legend=MapLegend(title=title, complete=True),
        regions=[MapRegion(key=region.key, name=region.name) for region in drawn],
        level=level,
    )


def _change_text(change: dict[str, Any]) -> str:
    if change["status"] == "too_short":
        return "not enough full weeks to compare"
    weeks = change["weeks"]
    if change["status"] == "too_few":
        return f"too few stories to call ({change['recent']} in the last {weeks} full weeks)"
    head = (
        f"{change['recent']} in the last {weeks} full weeks, "
        f"{change['before']} in the {weeks} before"
    )
    if change["steady"]:
        return head + ": about the same"
    if change["percent"] is None:
        return head
    return head + f": {abs(change['percent'])}% {'more' if change['percent'] > 0 else 'fewer'}"


def news_compare_places(
    store: NewsStore,
    *,
    regions: list[dict[str, Any]],
    topic: str | None = None,
    include_mentions: bool = False,
) -> CompareFetchResult:
    """Two to four places, or groups of places, side by side, with a map and charts."""
    topic_id, note = resolve_topic(topic)
    if note:
        return [], note, None, None
    if not 2 <= len(regions) <= compare.MAX_REGIONS:
        wrong = f"Compare two to {compare.MAX_REGIONS} regions; {len(regions)} were given."
        return [], wrong, None, None

    munis = _municipalities()
    gazetteer = Gazetteer(munis)
    districts = GeoStore().read_districts()
    built, problems = _comparison_regions(regions, gazetteer, districts)
    if problems:
        return [], " ".join(problems) + " Nothing was compared.", None, None
    if len(built) < 2:
        return [], "Fewer than two regions could be read, so nothing was compared.", None, None

    result = compare.compare(
        store,
        built,
        topic=topic_id,
        include_mentioned=include_mentions,
        municipalities=munis,
        districts=districts,
    )
    names = [region.name for region in built]
    topic_label = TOPIC_BY_ID[topic_id].label if topic_id else None
    window = _window_label(store)

    rows: Rows = []
    for entry in result["regions"]:
        region: Region = entry["region"]
        stories = entry["stories"]
        row: dict[str, Any] = {"place": region.name, "kind": compare.KIND_LABEL[region.kind]}
        if region.kind == "group":
            row["made_of"] = ", ".join(part.name for part in region.parts)
        row |= {
            "population": entry["population"],
            "stories": stories,
            f"per_{compare.PER_RESIDENTS // 1000}k_residents": entry["per_residents"],
            "outlets": len(entry["outlets"]),
            "main_outlets": ", ".join(f"{d} {n}" for d, n in entry["outlets"].most_common(3)),
        }
        if topic_id is None:
            row["main_topics"] = ", ".join(
                f"{TOPIC_BY_ID[t].short} {round(100 * n / stories)}%"
                for t, n in entry["topics"].most_common(4)
                if t in TOPIC_BY_ID
            )
            row["civic_stories"] = entry["civic"]
        row["published_by_outlets_based_here"] = entry["published_here"]
        if entry["category"]:
            row["desert_map"] = compare.CATEGORY_LABEL[entry["category"]]
        else:
            share = compare.desert_share(entry)
            row["desert_map"] = (
                f"{share:g}% of residents in a desert" if share is not None else None
            )
        row["recent_weeks"] = _change_text(entry["change"])
        rows.append(row)

    weekly = next((c for c in result["charts"] if c["id"] == "weekly"), None)
    parts = [
        f"Comparing {_joined(names)} {window}: stories mainly about each place"
        + (", passing mentions included" if include_mentions else "")
        + (f", main topic {topic_label}" if topic_label else "")
        + "."
    ]
    if result["shared_stories"] is not None:
        parts.append(f"{result['shared_stories']} of those stories were about both.")
    else:
        parts.append("A story about more than one of these places counts for each.")
    if weekly:
        first, last = weekly["categories"][0], weekly["category_ids"][-1]
        per_week = "; ".join(
            f"{entry['region'].name} "
            + ", ".join(str(week["stories"]) for week in entry["weeks"] if not week["partial"])
            for entry in result["regions"]
        )
        parts.append(f"Stories a week, full weeks {first} to {last}: {per_week}.")
        if weekly["unit"] != "stories":
            parts.append(
                "The weekly chart is per 10,000 residents, since these places differ "
                "too much in size for their counts to share a scale."
            )
    if any(part.kind in ("house", "senate") for region in built for part in region.parts):
        parts.append(
            "A district holds the stories about each of its towns, so a story about a "
            "split town counts in each of its districts, and its per-resident figure is "
            "taken over those whole towns."
        )
    parts.append(
        "Desert figures follow the desert map's rule over the whole window"
        + (", whatever the topic" if topic_id else "")
        + f"; residents are {result['population_source'] or 'not loaded'}."
    )
    note = " ".join(parts)

    title = f"{_joined(names)}" + (f": {topic_label}" if topic_label else "")
    spec = _region_map(built, title, munis, districts)
    comparison = Comparison(
        title=title,
        window=_window_title(store),
        topic=topic_label,
        regions=[
            CompareRegion(
                key=entry["region"].key,
                name=entry["region"].name,
                kind=entry["region"].kind,
                parts=[part.name for part in entry["region"].parts],
                population=entry["population"],
                stories=entry["stories"],
            )
            for entry in result["regions"]
        ],
        charts=[CompareChart.model_validate(chart) for chart in result["charts"]],
    )
    return rows, note, spec, comparison
