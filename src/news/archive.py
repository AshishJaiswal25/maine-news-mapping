"""The article archive: every outlet copy in the window, with its text.

The one export that carries article text. It writes into a clone of the
private GitHub repo ``AshishJaiswal25/maine-news-articles``, which
``scripts/archive-articles.sh`` commits after the daily update, so the
project's researchers have the articles the map is built from. Nothing here
goes into this repo, the deploy snapshot or the CSV export
(``src.news.export``), which stay text-free: the text is the publishers',
shared privately for research only.

    articles/YYYY-MM-DD.jsonl   one line per outlet copy published that day:
                                metadata, places, topics and the text
    metadata/YYYY-MM.csv        the same rows without the text, for Excel
    README.md                   what the fields mean, and the totals

A day is rewritten while it is in the window, so later tagging reaches it,
and kept as it was once the window has rolled past it. The CSVs and the
totals are rebuilt from every day file, kept ones included, a line at a time,
so the archive can outgrow memory.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import string
from collections import defaultdict
from pathlib import Path
from typing import Any

from src.geo.schemas import Municipality
from src.geo.store import GeoStore
from src.news.export import TOPIC_LABEL, district_finder, numbers, place_namer
from src.news.outlets import outlet_for
from src.news.store import NewsStore
from src.utils.config import settings

# The README written into the archive, with its totals filled in.
README_TEMPLATE = Path(__file__).with_name("archive_readme.md")

CSV_COLUMNS = [
    "id",
    "story_id",
    "dedup_reason",
    "published_at",
    "outlet",
    "title",
    "url",
    "scope",
    "main_topic",
    "also_topics",
    "primary_places",
    "mentioned_places",
    "counties",
    "house_districts",
    "senate_districts",
    "text_status",
    "text_chars",
]


def article_rows(
    store: NewsStore,
    municipalities: list[Municipality],
    districts: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """One record per outlet copy in the window, text included.

    Each town carries the House and Senate districts it is in (several, for a
    split town), and the record the districts all its places reach.
    """
    place_of = place_namer(municipalities)
    districts_of = district_finder(
        districts if districts is not None else GeoStore().read_districts()
    )
    runs = store.geotag_runs()
    topic_runs = store.topic_runs()
    topics = store.story_topics()
    texts = store.texts()
    tags_by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tag in store.geotags():
        tags_by_group[tag["group_id"]].append(tag)

    rows: list[dict[str, Any]] = []
    for group in store.groups():
        group_id = group["group_id"]
        run = runs.get(group_id)
        topic_run = topic_runs.get(group_id)
        topic = topics.get(group_id, {"main": None, "also": []})
        places = []
        for tag in sorted(
            tags_by_group.get(group_id, []),
            key=lambda t: (t["role"] != "primary", place_of(t["geoid"])[0]),
        ):
            name, kind, county = place_of(tag["geoid"])
            seats = districts_of([tag["geoid"]])
            places.append(
                {
                    "geoid": tag["geoid"],
                    "name": name,
                    "type": kind,
                    "county": county,
                    "role": tag["role"],
                    "house_districts": seats["house"],
                    "senate_districts": seats["senate"],
                }
            )
        story_seats = districts_of([place["geoid"] for place in places])

        for member in group["members"]:
            outlet = outlet_for(member["domain"])
            text = texts.get(member["id"], {})
            rows.append(
                {
                    "id": member["id"],
                    "story_id": group_id,
                    "dedup_reason": member["reason"],
                    "published_at": member["published_at"],
                    "outlet": member["domain"],
                    "outlet_home_town": outlet.home_town if outlet else None,
                    "outlet_home_county": outlet.home_county if outlet else None,
                    "outlet_reach": outlet.reach if outlet else None,
                    "title": member["title"],
                    "url": member["url"],
                    "language": member["language"],
                    "scope": run["scope"] if run else None,
                    "places": places,
                    "house_districts": story_seats["house"],
                    "senate_districts": story_seats["senate"],
                    "main_topic": TOPIC_LABEL.get(topic["main"], topic["main"])
                    if topic["main"]
                    else None,
                    "also_topics": [TOPIC_LABEL.get(t, t) for t in topic["also"]],
                    "geotag_status": run["status"] if run else "not_tagged",
                    "topic_status": topic_run["status"] if topic_run else "not_classified",
                    "text_status": text.get("status", "not_fetched"),
                    "text_chars": len(text.get("text") or ""),
                    "text_fetched_at": text.get("fetched_at"),
                    "text": text.get("text") or None,
                }
            )
    return rows


def _csv_row(row: dict[str, Any]) -> dict[str, Any]:
    by_role: dict[str, list[str]] = {"primary": [], "mentioned": []}
    counties: list[str] = []
    for place in row["places"]:
        by_role[place["role"]].append(place["name"])
        if place["county"] and place["county"] not in counties:
            counties.append(place["county"])
    flat = {column: row.get(column) for column in CSV_COLUMNS}
    flat.update(
        also_topics="; ".join(row["also_topics"]),
        primary_places="; ".join(by_role["primary"]),
        mentioned_places="; ".join(by_role["mentioned"]),
        counties="; ".join(counties),
        # A day written before districts were added has none to give.
        house_districts=numbers(row.get("house_districts") or []),
        senate_districts=numbers(row.get("senate_districts") or []),
    )
    return flat


def write_archive(
    store: NewsStore,
    out_dir: Path,
    municipalities: list[Municipality],
    *,
    today: dt.date | None = None,
    districts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write the window's days into ``out_dir`` and rebuild the CSVs and README.

    Returns the archive's totals, kept days included.
    """
    days_dir = out_dir / "articles"
    days_dir.mkdir(parents=True, exist_ok=True)

    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in article_rows(store, municipalities, districts):
        by_day[row["published_at"][:10]].append(row)
    for day, rows in by_day.items():
        rows.sort(key=lambda r: (r["published_at"], r["id"]))
        with (days_dir / f"{day}.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    # Every day archived so far, the ones the window has rolled past included.
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    articles = with_text = 0
    stories: set[str] = set()
    outlets: set[str] = set()
    days = sorted(path.stem for path in days_dir.glob("*.jsonl"))
    for day in days:
        with (days_dir / f"{day}.jsonl").open(encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                articles += 1
                with_text += row["text"] is not None
                stories.add(row["story_id"])
                outlets.add(row["outlet"])
                by_month[day[:7]].append(_csv_row(row))

    csv_dir = out_dir / "metadata"
    csv_dir.mkdir(exist_ok=True)
    for month, rows in by_month.items():
        # A byte-order mark so Excel opens accented names intact.
        with (csv_dir / f"{month}.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    totals = {
        "articles": articles,
        "with_text": with_text,
        "stories": len(stories),
        "outlets": len(outlets),
        "first_day": days[0] if days else None,
        "last_day": days[-1] if days else None,
        "days": len(days),
        "window_days": len(by_day),
    }
    (out_dir / "README.md").write_text(_readme(totals, today or dt.date.today()), encoding="utf-8")
    return totals


def _day(iso: str | None) -> str:
    return dt.date.fromisoformat(iso).strftime("%b %-d, %Y") if iso else "none yet"


def _readme(totals: dict[str, Any], today: dt.date) -> str:
    template = string.Template(README_TEMPLATE.read_text(encoding="utf-8"))
    return template.substitute(
        articles=f"{totals['articles']:,}",
        with_text=f"{totals['with_text']:,}",
        stories=f"{totals['stories']:,}",
        outlets=f"{totals['outlets']:,}",
        first_day=_day(totals["first_day"]),
        last_day=_day(totals["last_day"]),
        days=f"{totals['days']:,}",
        updated=_day(today.isoformat()),
        collection=settings.mediacloud_collection_id,
        model=settings.news_geotag_model,
        window_days=settings.news_window_days,
    )
