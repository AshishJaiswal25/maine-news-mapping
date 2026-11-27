"""Side-by-side numbers for two to four places, for Ask's comparisons.

A region is one place or a named group of them: a town, a county, a House or
Senate district, all of Maine, or several of those taken together ("the
Midcoast" as four counties). Every number is counted by the rules the map
uses, through the same helpers, so a comparison never disagrees with the map
or the story lists beside it:

- stories are the distinct story groups mainly about a place inside the
  region (passing mentions too, when asked), about Maine;
- a district holds the stories about any of its towns, as on the map;
- the desert shares are the desert map's, residents of on-scale places.

A story about two of the regions counts for both. The note says how many such
stories there are, so a reader is not left adding the columns up.

The charts are a fixed menu built from these counts. Which of them an answer
shows is the model's choice; what they show never is.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from src.geo import Gazetteer, GeoStore
from src.geo import districts as legislative
from src.geo.schemas import Municipality
from src.news import deserts as desert_rules
from src.news.query import (
    UNCLASSIFIED,
    place_test,
    published_inside,
    tags_inside,
    trend_change,
    weekly_stories,
)
from src.news.store import NewsStore
from src.prompts.topic_prompts import TOPICS

PartKind = Literal["town", "county", "house", "senate", "state", "rest"]
RegionKind = Literal["town", "county", "house", "senate", "state", "rest", "group"]
ChartId = Literal["stories", "per_resident", "topics", "weekly", "deserts", "outlets"]

CHART_IDS: tuple[ChartId, ...] = (
    "stories",
    "per_resident",
    "topics",
    "weekly",
    "deserts",
    "outlets",
)
# Shown when the answer does not pick: the size, the size for the population,
# what the stories were about, and how they ran week to week.
DEFAULT_CHARTS: tuple[ChartId, ...] = ("stories", "per_resident", "topics", "weekly")

MAX_REGIONS = 4
MAX_PARTS = 16
PER_RESIDENTS = 10_000
# Topic rows in the topic chart: the ones with the largest shares across the
# regions. More than six crowds a chat-width chart without adding a finding.
TOPIC_ROWS = 6
# How many times the busiest place's weekly stories may run to the quietest's
# before the weekly chart is drawn per resident instead of as counts.
SCALE_RATIO = 4
# The desert map's four on-scale categories, which its shares are taken over.
ON_SCALE = ("covered", "thin", "civic_desert", "news_desert")

TOPIC_BY_ID = {topic.id: topic for topic in TOPICS}
CATEGORY_LABEL = {category.id: category.label for category in desert_rules.CATEGORIES}


@dataclass(frozen=True)
class Part:
    """One place a region is made of. ``geoid`` is None for all of Maine, and
    for the rest of Maine: everywhere outside the comparison's other regions."""

    geoid: str | None
    name: str
    kind: PartKind


@dataclass(frozen=True)
class Region:
    key: str
    name: str
    parts: tuple[Part, ...]

    @property
    def kind(self) -> RegionKind:
        return self.parts[0].kind if len(self.parts) == 1 else "group"


KIND_LABEL: dict[RegionKind, str] = {
    "town": "town",
    "county": "county",
    "house": "House district",
    "senate": "Senate district",
    "state": "all of Maine",
    "rest": "rest of Maine",
    "group": "group of places",
}


def town_weights(
    part: Part, municipalities: Sequence[Municipality], districts: dict[str, Any] | None
) -> dict[str, float]:
    """Each town's share of residents inside the part: 1 for a whole town."""
    if part.geoid is None:
        return {m.geoid: 1.0 for m in municipalities}
    if legislative.DISTRICT_ID.match(part.geoid):
        towns = legislative.towns_by_district(districts).get(part.geoid, [])
        return {town["geoid"]: float(town["share"]) for town in towns}
    if len(part.geoid) == 5:
        return {m.geoid: 1.0 for m in municipalities if m.geoid[:5] == part.geoid}
    return {part.geoid: 1.0}


def _weights(
    region: Region, municipalities: Sequence[Municipality], districts: dict[str, Any] | None
) -> dict[str, float]:
    """A region's towns and the share of each one's residents it holds.

    Parts that overlap (a town and its county) are not counted twice: no town
    holds more than all of its residents. Two parts of a split town add up.
    """
    weights: dict[str, float] = {}
    for part in region.parts:
        for geoid, share in town_weights(part, municipalities, districts).items():
            weights[geoid] = min(1.0, weights.get(geoid, 0.0) + share)
    return weights


def _holds(region: Region, districts: dict[str, Any] | None) -> Callable[[str], bool]:
    tests = [place_test(part.geoid, districts) for part in region.parts]
    return lambda place: any(test(place) for test in tests)


def _share(part: float, whole: float) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def compare(
    store: NewsStore,
    regions: Sequence[Region],
    *,
    topic: str | None = None,
    include_mentioned: bool = False,
    municipalities: list[Municipality] | None = None,
    districts: dict[str, Any] | None = None,
    population: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Every number the comparison shows, per region, and the charts built from them.

    ``topic`` keeps the stories whose main topic it is. The desert categories
    are the desert map's whatever the topic, since its rule needs every story.
    """
    geo = GeoStore()
    municipalities = municipalities or geo.read_municipalities()
    if districts is None:
        districts = geo.read_districts()
    if population is None:
        population = geo.read_population()
    people: dict[str, int] = (population or {}).get("population", {})
    gazetteer = Gazetteer(municipalities)

    topics = store.story_topics()
    members = {group["group_id"]: group["members"] for group in store.groups()}
    desert_map = desert_rules.deserts(
        store, municipalities=municipalities, population=population, districts=districts
    )
    places = desert_map["places"]

    def keep(group_id: str) -> bool:
        return topic is None or (topics.get(group_id) or {}).get("main") == topic

    # The rest of Maine is what the named regions leave: a story is in it when
    # it is about a place outside all of them, and so are their residents.
    named = [region for region in regions if region.kind != "rest"]
    named_tests = [_holds(region, districts) for region in named]
    taken: dict[str, float] = defaultdict(float)
    for region in named:
        for geoid, share in _weights(region, municipalities, districts).items():
            taken[geoid] += share

    def outside_named(place: str) -> bool:
        return not any(test(place) for test in named_tests)

    measured: list[dict[str, Any]] = []
    for region in regions:
        holds = outside_named if region.kind == "rest" else _holds(region, districts)
        groups = {
            group_id
            for group_id in tags_inside(store, holds, include_mentioned=include_mentioned)
            if keep(group_id)
        }
        published = {
            group_id
            for group_id in published_inside(
                store, holds, include_mentioned=include_mentioned, gazetteer=gazetteer
            )
            if keep(group_id)
        }
        outlets = Counter(
            domain
            for group_id in groups
            for domain in {member["domain"] for member in members.get(group_id, [])}
        )
        mix = Counter(
            (topics.get(group_id) or {}).get("main") or UNCLASSIFIED for group_id in groups
        )
        civic = sum(n for topic_id, n in mix.items() if topic_id in desert_rules.CIVIC_TOPICS)

        if region.kind == "rest":
            left = {m.geoid: 1.0 - min(1.0, taken.get(m.geoid, 0.0)) for m in municipalities}
            weights = {geoid: share for geoid, share in left.items() if share > 0}
            # Its stories leave out every story about a town any region touches.
            counted = [m.geoid for m in municipalities if not taken.get(m.geoid)]
        else:
            weights = _weights(region, municipalities, districts)
            # A story about a split town counts for each district holding part
            # of it, so per resident is over the whole towns whose stories count.
            counted = [geoid for geoid, share in weights.items() if share > 0]
        residents = round(sum(people.get(g, 0) * w for g, w in weights.items())) if people else None
        reach = sum(people.get(geoid, 0) for geoid in counted) if people else None
        by_category: dict[str, float] = defaultdict(float)
        for geoid, weight in weights.items():
            place = places.get(geoid)
            if place is not None:
                by_category[place["category"]] += (place["population"] or 0) * weight

        weeks = weekly_stories(store, groups)
        measured.append(
            {
                "region": region,
                "groups": groups,
                "stories": len(groups),
                "published_here": len(published),
                "outlets": outlets,
                "topics": mix,
                "civic": civic,
                "population": residents,
                "reach": reach,
                "per_residents": round(PER_RESIDENTS * len(groups) / reach, 1) if reach else None,
                "residents_by_category": by_category,
                # A single town has one category; anything larger, a share.
                "category": (
                    places.get(region.parts[0].geoid or "", {}).get("category")
                    if region.kind == "town"
                    else None
                ),
                "weeks": weeks,
                "change": trend_change(weeks),
            }
        )

    shared = len(measured[0]["groups"] & measured[1]["groups"]) if len(measured) == 2 else None
    return {
        "window": store.get_meta("window"),
        "topic": topic,
        "include_mentioned": include_mentioned,
        "regions": measured,
        "shared_stories": shared,
        "charts": _charts(measured, topic=topic, people=bool(people)),
        "population_source": (population or {}).get("estimate"),
        "desert_rule_minimum": desert_map["rule"]["covered_minimum"],
    }


def desert_share(entry: dict[str, Any]) -> float | None:
    """Share of the region's on-scale residents living in a desert, as on the map."""
    counts = entry["residents_by_category"]
    seen = sum(counts.get(c, 0) for c in ON_SCALE)
    return _share(sum(counts.get(c, 0) for c in desert_rules.DESERTS), seen)


def _charts(
    measured: list[dict[str, Any]], *, topic: str | None, people: bool
) -> list[dict[str, Any]]:
    """Every chart this comparison can show, in menu order.

    A chart the numbers cannot support is left out rather than drawn empty:
    no per-resident chart without population, no topic chart for one topic.
    """
    keys = [entry["region"].key for entry in measured]

    def bars(
        chart_id: ChartId, title: str, unit: str, values: list[Any], note: str | None = None
    ) -> dict[str, Any]:
        return {
            "id": chart_id,
            "title": title,
            "form": "bars",
            "unit": unit,
            "categories": [],
            "category_ids": [],
            "series": [
                {"region": key, "values": [value]} for key, value in zip(keys, values, strict=True)
            ],
            "note": note,
        }

    charts: list[dict[str, Any]] = [
        bars(
            "stories",
            "Stories mainly about each place",
            "stories",
            [entry["stories"] for entry in measured],
            "A story about two of these places counts for both.",
        )
    ]

    if people and all(entry["per_residents"] is not None for entry in measured):
        split = any(entry["reach"] != entry["population"] for entry in measured)
        charts.append(
            bars(
                "per_resident",
                f"Stories per {PER_RESIDENTS:,} residents",
                f"stories per {PER_RESIDENTS:,} residents",
                [entry["per_residents"] for entry in measured],
                "Residents from the Census 2024 estimates."
                + (
                    " A district sharing a split town is taken over that whole town, since "
                    "every story about the town counts for it."
                    if split
                    else ""
                ),
            )
        )

    if topic is None and all(entry["stories"] for entry in measured):
        shares = {
            topic_id: [
                _share(entry["topics"].get(topic_id, 0), entry["stories"]) or 0.0
                for entry in measured
            ]
            for topic_id in TOPIC_BY_ID
        }
        top = sorted(
            (topic_id for topic_id in shares if any(shares[topic_id])),
            key=lambda topic_id: -sum(shares[topic_id]),
        )[:TOPIC_ROWS]
        if top:
            charts.append(
                {
                    "id": "topics",
                    "title": "What the stories were mainly about",
                    "form": "grouped",
                    "unit": "% of each place's stories",
                    "categories": [TOPIC_BY_ID[topic_id].label for topic_id in top],
                    "category_ids": top,
                    "series": [
                        {"region": key, "values": [shares[topic_id][i] for topic_id in top]}
                        for i, key in enumerate(keys)
                    ],
                    "note": f"The {len(top)} topics with the largest shares across these places.",
                }
            )

    full = [week for week in measured[0]["weeks"] if not week["partial"]]
    if len(full) >= 2:
        counts = [
            [week["stories"] for week in entry["weeks"] if not week["partial"]]
            for entry in measured
        ]
        # Places of very different size cannot share a scale: the smaller
        # ones' lines would lie flat along the floor. Per resident they can.
        means = [sum(row) / len(row) for row in counts]
        per_resident = (
            people
            and all(entry["reach"] for entry in measured)
            and max(means) > SCALE_RATIO * max(min(means), 0.5)
        )
        if per_resident:
            values = [
                [round(PER_RESIDENTS * n / entry["reach"], 1) for n in row]
                for row, entry in zip(counts, measured, strict=True)
            ]
            title = f"Stories a week per {PER_RESIDENTS:,} residents"
            unit = f"stories per {PER_RESIDENTS:,} residents"
            note = (
                "Per resident, since these places differ too much in size for their "
                "counts to share a scale. Full Monday-to-Sunday weeks."
            )
        else:
            values = [[float(n) for n in row] for row in counts]
            title, unit = "Stories a week", "stories"
            note = "Full Monday-to-Sunday weeks; the part-weeks at either end are left out."
        charts.append(
            {
                "id": "weekly",
                "title": title,
                "form": "lines",
                "unit": unit,
                "categories": [week["start"] for week in full],
                "category_ids": [week["end"] for week in full],
                "series": [
                    {"region": key, "values": row} for key, row in zip(keys, values, strict=True)
                ],
                "note": note,
            }
        )

    # A single town's share is all or nothing; its category says it better.
    if people and any(entry["region"].kind != "town" for entry in measured):
        rows = []
        for entry in measured:
            counts = entry["residents_by_category"]
            seen = sum(counts.get(c, 0) for c in ON_SCALE)
            rows.append([_share(counts.get(c, 0), seen) for c in ON_SCALE])
        if all(any(value is not None for value in row) for row in rows):
            charts.append(
                {
                    "id": "deserts",
                    "title": "Residents by desert category",
                    "form": "stacked",
                    "unit": "% of residents",
                    "categories": [CATEGORY_LABEL[c] for c in ON_SCALE],
                    "category_ids": list(ON_SCALE),
                    "series": [
                        {"region": key, "values": row} for key, row in zip(keys, rows, strict=True)
                    ],
                    "note": (
                        "The desert map's categories over the whole window, whatever the "
                        "topic. Places the index can't see, and places with no town "
                        "government, are left out of the shares."
                    ),
                }
            )

    charts.append(
        bars(
            "outlets",
            "Outlets with a story mainly about each place",
            "outlets",
            [len(entry["outlets"]) for entry in measured],
        )
    )
    return charts
