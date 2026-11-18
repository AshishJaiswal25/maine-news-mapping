"""CSV export of the news window: stories, their places, and every outlet copy.

Three tables that join on ``story_id`` (the dedup group id), so they load
straight into Excel, R or pandas, and one summary:

    stories.csv        one row per distinct story: topics, scope, places and
                       the legislative districts those places are in
    story_places.csv   one row per story and place it was tagged to
    story_copies.csv   one row per outlet copy Media Cloud returned
    outlet_topics.csv  the Network tab's topic matrix: each outlet's stories
                       about Maine, by main topic

Article text is never written. It is publishers' text, kept locally only to
tag from (see ``src.news.store``), and a CSV is exactly the kind of file that
gets passed around. Each copy records whether its text was fetched instead.
The text goes only to the private research archive (``src.news.archive``).

Files are UTF-8 with a byte-order mark so Excel opens accented names intact.
"""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.geo import districts as legislative
from src.geo.gazetteer import MAINE_COUNTIES
from src.geo.schemas import Municipality
from src.geo.store import GeoStore
from src.news.outlets import outlet_for
from src.news.store import NewsStore
from src.prompts.topic_prompts import TOPICS

TOPIC_LABEL = {topic.id: topic.label for topic in TOPICS}
MAINE_SCOPES = ("local", "regional", "statewide")

STORY_COLUMNS = [
    "story_id",
    "published_at",
    "title",
    "url",
    "outlets",
    "copies",
    "scope",
    "input_basis",
    "main_topic",
    "main_topic_label",
    "also_topics",
    "also_topic_labels",
    "primary_places",
    "primary_geoids",
    "mentioned_places",
    "mentioned_geoids",
    "counties",
    "house_districts",
    "senate_districts",
    "unresolved_places",
    "geotag_status",
    "topic_status",
]

PLACE_COLUMNS = [
    "story_id",
    "geoid",
    "place",
    "place_type",
    "county",
    "house_districts",
    "senate_districts",
    "role",
    "name_as_written",
    "evidence",
    "main_topic",
    "main_topic_label",
    "scope",
    "title",
]

COPY_COLUMNS = [
    "copy_id",
    "story_id",
    "dedup_reason",
    "outlet",
    "outlet_home_town",
    "outlet_home_county",
    "outlet_reach",
    "home_town_verified",
    "published_at",
    "title",
    "url",
    "text_status",
]


def _join(values: list[str]) -> str:
    return "; ".join(values)


def numbers(values: list[int]) -> str:
    """District numbers as a CSV cell: "113; 114"."""
    return _join([str(value) for value in values])


def district_finder(
    districts: dict[str, Any] | None,
) -> Callable[[list[str]], dict[str, list[int]]]:
    """A lookup of the House and Senate district numbers for a set of GEOIDs.

    Towns only: a county is not inside one district. A town split between
    districts gives all of them, so the numbers are every district the places
    reach, not one seat each.
    """
    by_town = legislative.district_numbers(districts)

    def find(geoids: list[str]) -> dict[str, list[int]]:
        return {
            chamber: sorted({n for geoid in geoids for n in by_town[chamber].get(geoid, [])})
            for chamber in legislative.CHAMBERS
        }

    return find


def _write(path: Path, columns: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def place_namer(municipalities: list[Municipality]) -> Callable[[str], tuple[str, str, str]]:
    """A lookup of (name, type, county) for a town or county GEOID."""
    towns = {m.geoid: m for m in municipalities}

    def place_of(geoid: str) -> tuple[str, str, str]:
        if len(geoid) == 5:
            county = f"{MAINE_COUNTIES.get(geoid[2:], geoid)} County"
            return county, "county", county
        town = towns.get(geoid)
        if town is None:
            return geoid, "", ""
        return (
            town.full_name,
            town.muni_type.value,
            f"{MAINE_COUNTIES.get(town.county_fips, town.county_fips)} County",
        )

    return place_of


def export_csv(
    store: NewsStore,
    out_dir: Path,
    municipalities: list[Municipality],
    districts: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Write the three tables to ``out_dir``; return row counts by file name."""
    out_dir.mkdir(parents=True, exist_ok=True)
    place_of = place_namer(municipalities)
    districts_of = district_finder(
        districts if districts is not None else GeoStore().read_districts()
    )

    groups = sorted(store.groups(), key=lambda g: (g["canonical"]["published_at"], g["group_id"]))
    runs = store.geotag_runs()
    topic_runs = store.topic_runs()
    topics = store.story_topics()
    texts = store.texts()
    tags_by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tag in store.geotags():
        tags_by_group[tag["group_id"]].append(tag)

    story_rows: list[dict[str, Any]] = []
    place_rows: list[dict[str, Any]] = []
    copy_rows: list[dict[str, Any]] = []

    for group in groups:
        group_id = group["group_id"]
        canonical = group["canonical"]
        run = runs.get(group_id)
        topic_run = topic_runs.get(group_id)
        topic = topics.get(group_id, {"main": None, "also": []})
        scope = run["scope"] if run else None
        tags = sorted(
            tags_by_group.get(group_id, []),
            key=lambda t: (t["role"] != "primary", place_of(t["geoid"])[0]),
        )

        by_role: dict[str, list[tuple[str, str]]] = {"primary": [], "mentioned": []}
        counties: list[str] = []
        for tag in tags:
            name, kind, county = place_of(tag["geoid"])
            by_role[tag["role"]].append((name, tag["geoid"]))
            if county and county not in counties:
                counties.append(county)
            seats = districts_of([tag["geoid"]])
            place_rows.append(
                {
                    "story_id": group_id,
                    "geoid": tag["geoid"],
                    "place": name,
                    "place_type": kind,
                    "county": county,
                    "house_districts": numbers(seats["house"]),
                    "senate_districts": numbers(seats["senate"]),
                    "role": tag["role"],
                    "name_as_written": tag["name"],
                    "evidence": tag["evidence"] or "",
                    "main_topic": topic["main"] or "",
                    "main_topic_label": TOPIC_LABEL.get(topic["main"] or "", ""),
                    "scope": scope or "",
                    "title": canonical["title"],
                }
            )

        unresolved = json.loads(run["unresolved"] or "[]") if run else []
        # Every district any of its places is in, primary or mentioned.
        seats = districts_of([tag["geoid"] for tag in tags])
        story_rows.append(
            {
                "story_id": group_id,
                "published_at": canonical["published_at"],
                "title": canonical["title"],
                "url": canonical["url"],
                "outlets": _join(sorted({m["domain"] for m in group["members"]})),
                "copies": len(group["members"]),
                "scope": scope or "",
                "input_basis": run["input_basis"] if run else "",
                "main_topic": topic["main"] or "",
                "main_topic_label": TOPIC_LABEL.get(topic["main"] or "", ""),
                "also_topics": _join(topic["also"]),
                "also_topic_labels": _join([TOPIC_LABEL.get(t, t) for t in topic["also"]]),
                "primary_places": _join([name for name, _ in by_role["primary"]]),
                "primary_geoids": _join([geoid for _, geoid in by_role["primary"]]),
                "mentioned_places": _join([name for name, _ in by_role["mentioned"]]),
                "mentioned_geoids": _join([geoid for _, geoid in by_role["mentioned"]]),
                "counties": _join(counties),
                "house_districts": numbers(seats["house"]),
                "senate_districts": numbers(seats["senate"]),
                "unresolved_places": _join(
                    [
                        entry.get("name", "")
                        + (f" ({entry['county']})" if entry.get("county") else "")
                        for entry in unresolved
                    ]
                ),
                "geotag_status": run["status"] if run else "not_tagged",
                "topic_status": topic_run["status"] if topic_run else "not_classified",
            }
        )

        for member in group["members"]:
            outlet = outlet_for(member["domain"])
            copy_rows.append(
                {
                    "copy_id": member["id"],
                    "story_id": group_id,
                    "dedup_reason": member["reason"],
                    "outlet": member["domain"],
                    "outlet_home_town": (outlet.home_town if outlet else None) or "",
                    "outlet_home_county": (outlet.home_county if outlet else None) or "",
                    "outlet_reach": outlet.reach if outlet else "",
                    "home_town_verified": outlet.verified if outlet else "",
                    "published_at": member["published_at"],
                    "title": member["title"],
                    "url": member["url"],
                    "text_status": texts.get(member["id"], {}).get("status", "not_fetched"),
                }
            )

    # Outlet x topic, as the Network tab's Topics view counts it: stories about
    # Maine (local, regional, statewide), each once per outlet that ran it.
    per_outlet: dict[str, Counter[str]] = defaultdict(Counter)
    for group in groups:
        run = runs.get(group["group_id"])
        main = topics.get(group["group_id"], {}).get("main")
        if not run or run["scope"] not in MAINE_SCOPES or main is None:
            continue
        for domain in {m["domain"] for m in group["members"]}:
            per_outlet[domain][main] += 1
    topic_rows: list[dict[str, Any]] = []
    for domain, counts in sorted(per_outlet.items(), key=lambda kv: -sum(kv[1].values())):
        outlet = outlet_for(domain)
        row: dict[str, Any] = {
            "outlet": domain,
            "outlet_home_town": (outlet.home_town if outlet else None) or "",
            "outlet_reach": outlet.reach if outlet else "",
            "maine_stories": sum(counts.values()),
        }
        row.update({t.label: counts.get(t.id, 0) for t in TOPICS})
        topic_rows.append(row)

    _write(out_dir / "stories.csv", STORY_COLUMNS, story_rows)
    _write(out_dir / "story_places.csv", PLACE_COLUMNS, place_rows)
    _write(out_dir / "story_copies.csv", COPY_COLUMNS, copy_rows)
    _write(
        out_dir / "outlet_topics.csv",
        ["outlet", "outlet_home_town", "outlet_reach", "maine_stories"] + [t.label for t in TOPICS],
        topic_rows,
    )
    return {
        "stories.csv": len(story_rows),
        "story_places.csv": len(place_rows),
        "story_copies.csv": len(copy_rows),
        "outlet_topics.csv": len(topic_rows),
    }
