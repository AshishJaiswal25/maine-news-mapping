"""News deserts: places the news window shows no local civic coverage for.

The definition, settled on 2026-10-15 (see the Decision section of
``docs/question-desert-score-methodology.md``):

* **Coverage means civic coverage.** A story counts toward the bar when Claude
  tagged the place as its main subject and its main topic is local government
  or schools. Other stories lift a place from "news desert" to "civic desert"
  but no further, because a town with only sports results and obituaries still
  has nobody reporting on its select board.
* **Categories, not a score.** The bar is about one civic story a month, scaled
  to the window, so the thresholds are explicit and arguable rather than hidden
  in a 0-1 index that implies more precision than the data has.
* **The index can be blind.** Where a town's own catalogued paper, or every
  locally based outlet in its county, is missing from Media Cloud's index, a
  zero there says nothing about the town, so it is reported as "can't tell"
  instead of as a desert.
* **Not every place is on the scale.** Unorganized territories and gores have
  no town government to cover, and the four tribal reservations are reported
  separately pending consultation.

Until the window holds 90 days the result is marked provisional: a small town
whose select board meets monthly can go two weeks without a story by chance.

Pure over the store's rows, so the rules are testable without a database
beyond a temporary one.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from src.geo import Gazetteer, GeoStore
from src.geo import districts as legislative
from src.geo.gazetteer import COUNTY_NAME_TO_FIPS, MAINE_COUNTIES
from src.geo.schemas import Municipality
from src.news.outlets import OUTLETS, normalize_domain
from src.news.query import home_geoid, maine_story_ids
from src.news.store import NewsStore
from src.utils.config import MAINE_STATE_FIPS

CIVIC_TOPICS = ("government", "education")
# The bar for "covered": about one civic story a month, scaled to the window.
CIVIC_PER_30_DAYS = 1.0
# Below this many days the categories are provisional.
FULL_WINDOW_DAYS = 90

NO_GOVERNMENT_TYPES = frozenset({"unorganized", "gore", "township"})
TRIBAL_TYPES = frozenset({"reservation"})
DESERTS = ("civic_desert", "news_desert")

# County shading: share of residents of on-scale places who live in a desert.
COUNTY_BREAKS = [10, 25, 50, 75, 100]


@dataclass(frozen=True)
class Category:
    id: str
    label: str
    description: str
    on_scale: bool = True


CATEGORIES: tuple[Category, ...] = (
    Category(
        "covered", "Covered", "About one story a month or more on local government or schools"
    ),
    Category(
        "thin", "Thin", "Some local government or school coverage, less than one story a month"
    ),
    Category(
        "civic_desert",
        "Civic desert",
        "Stories about the place, but none about its government or schools",
    ),
    Category("news_desert", "News desert", "No story mainly about the place"),
    Category(
        "cant_tell",
        "Can't tell",
        "Would be a desert, but its local paper, or every outlet based in its county, "
        "is missing from Media Cloud's index",
    ),
    Category(
        "no_government",
        "No town government",
        "Unorganized territory or gore: no select board or school board to report on",
        on_scale=False,
    ),
    Category(
        "tribal",
        "Tribal nation",
        "Reported separately, pending consultation",
        on_scale=False,
    ),
)

CAVEAT = (
    "A desert here means no story in Media Cloud's index of Maine outlets was mainly about "
    "the place's local government or schools in the window. It measures that index, which "
    "misses many small weeklies, newsletters and community groups, so a place can be a "
    "desert on this map and still have local information. Places were tagged by Claude "
    "and checked against Census boundaries."
)


def covered_minimum(days: int) -> int:
    """Civic stories needed to count as covered in a window of ``days``."""
    return max(1, math.ceil(days * CIVIC_PER_30_DAYS / 30))


def classify(muni_type: str, stories: int, civic: int, days: int, blind: bool) -> str:
    """The category for one place. ``blind``: its county is invisible to the index."""
    if muni_type in NO_GOVERNMENT_TYPES:
        return "no_government"
    if muni_type in TRIBAL_TYPES:
        return "tribal"
    if civic >= covered_minimum(days):
        return "covered"
    if civic > 0:
        return "thin"
    if blind:
        return "cant_tell"
    return "civic_desert" if stories > 0 else "news_desert"


def blind_counties(domains: Iterable[str]) -> set[str]:
    """County FIPS codes with no locally based outlet among ``domains``.

    ``domains`` are the outlets that published in the window. A county whose
    papers are all missing from the index is one the index cannot see, whether
    those papers exist or not.
    """
    active = {normalize_domain(domain) for domain in domains}
    seen: set[str] = set()
    for outlet in OUTLETS:
        if not (outlet.maine and outlet.reach == "local" and outlet.home_county):
            continue
        fips = COUNTY_NAME_TO_FIPS.get(outlet.home_county.lower())
        if fips and outlet.domain in active:
            seen.add(fips)
    return set(MAINE_COUNTIES) - seen


def dark_towns(domains: Iterable[str], gazetteer: Gazetteer) -> set[str]:
    """GEOIDs of towns whose catalogued local outlets are all missing from ``domains``.

    Lincoln has the Lincoln News, but if the Lincoln News is not in the index,
    the index cannot see Lincoln, whatever the rest of Penobscot County shows.
    Bangor has several local outlets, so one of them missing does not hide it.
    """
    active = {normalize_domain(domain) for domain in domains}
    seen: dict[str, bool] = {}
    for outlet in OUTLETS:
        if not (outlet.maine and outlet.reach == "local"):
            continue
        geoid, _ = home_geoid(outlet.domain, gazetteer)
        if geoid:
            seen[geoid] = seen.get(geoid, False) or outlet.domain in active
    return {geoid for geoid, any_active in seen.items() if not any_active}


def deserts(
    store: NewsStore,
    *,
    municipalities: list[Municipality] | None = None,
    population: dict[str, Any] | None = None,
    districts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Every place's category, with counts, population and the county and district shares."""
    geo = GeoStore()
    municipalities = municipalities or geo.read_municipalities()
    if districts is None:
        districts = geo.read_districts()
    if population is None:
        population = geo.read_population()
    people: dict[str, int] = (population or {}).get("population", {})

    window = store.get_meta("window") or {}
    days = int(window.get("days") or 0) or 1
    topics = store.story_topics()

    stories: dict[str, set[str]] = defaultdict(set)
    civic: dict[str, set[str]] = defaultdict(set)
    maine = maine_story_ids(store)
    for tag in store.geotags():
        if tag["role"] != "primary" or len(tag["geoid"]) != 10:
            continue
        if tag["group_id"] not in maine:
            continue
        stories[tag["geoid"]].add(tag["group_id"])
        if (topics.get(tag["group_id"]) or {}).get("main") in CIVIC_TOPICS:
            civic[tag["geoid"]].add(tag["group_id"])

    domains = {story["domain"] for story in store.stories()}
    blind = blind_counties(domains)
    dark = dark_towns(domains, Gazetteer(municipalities))

    places: dict[str, dict[str, Any]] = {}
    for m in municipalities:
        why = "county" if m.county_fips in blind else "paper" if m.geoid in dark else None
        category = classify(
            m.muni_type.value,
            len(stories.get(m.geoid, ())),
            len(civic.get(m.geoid, ())),
            days,
            why is not None,
        )
        places[m.geoid] = {
            "category": category,
            # Why the index cannot see the place, where that decided its category.
            "blind": why if category == "cant_tell" else None,
            "stories": len(stories.get(m.geoid, ())),
            "civic": len(civic.get(m.geoid, ())),
            "population": people.get(m.geoid),
        }

    # Residents of on-scale places, and of those in a desert, per county.
    in_desert: dict[str, int] = defaultdict(int)
    on_scale: dict[str, int] = defaultdict(int)
    for m in municipalities:
        place = places[m.geoid]
        if place["category"] in ("no_government", "tribal", "cant_tell"):
            continue
        weight = place["population"] if people else 1
        on_scale[m.county_fips] += weight or 0
        if place["category"] in DESERTS:
            in_desert[m.county_fips] += weight or 0
    county_values = {
        f"{MAINE_STATE_FIPS}{fips}": round(100 * in_desert[fips] / total, 1)
        for fips, total in on_scale.items()
        if total and fips not in blind
    }

    # The same share per legislative district. A split town's residents are
    # divided by the 2020 blocks in each part, and a district whose towns the
    # index cannot see at all is left out, as a blind county is.
    district_values: dict[str, dict[str, float]] = {}
    for chamber in legislative.CHAMBERS:
        shares: dict[str, float] = {}
        for row in (districts or {}).get("chambers", {}).get(chamber, []):
            seen = desert = 0.0
            for town in row["towns"]:
                found = places.get(town["geoid"])
                if found is None or found["category"] in ("no_government", "tribal", "cant_tell"):
                    continue
                weight = (found["population"] or 0) * town["share"] if people else town["share"]
                seen += weight
                if found["category"] in DESERTS:
                    desert += weight
            if seen:
                shares[row["id"]] = round(100 * desert / seen, 1)
        district_values[chamber] = shares

    def residents(*ids: str) -> int | None:
        if not people:
            return None
        return sum(p["population"] or 0 for p in places.values() if p["category"] in ids)

    categories = [
        {
            "id": c.id,
            "label": c.label,
            "description": c.description,
            "on_scale": c.on_scale,
            "places": sum(1 for p in places.values() if p["category"] == c.id),
            "population": residents(c.id),
        }
        for c in CATEGORIES
    ]
    organized = residents("covered", "thin", "civic_desert", "news_desert", "cant_tell")
    desert_people = residents(*DESERTS)

    return {
        "window": window,
        "days": days,
        "provisional": days < FULL_WINDOW_DAYS,
        "full_window_days": FULL_WINDOW_DAYS,
        "rule": {
            "civic_topics": list(CIVIC_TOPICS),
            "covered_minimum": covered_minimum(days),
            "civic_per_30_days": CIVIC_PER_30_DAYS,
        },
        "categories": categories,
        "places": places,
        "county_values": county_values,
        "county_breaks": COUNTY_BREAKS,
        "district_values": district_values,
        "blind_counties": sorted(f"{MAINE_STATE_FIPS}{fips}" for fips in blind),
        "headline": {
            "desert_population": desert_people,
            "organized_population": organized,
            "share": round(100 * desert_people / organized, 1)
            if desert_people is not None and organized
            else None,
        },
        "population_source": (population or {}).get("estimate"),
        "caveat": CAVEAT,
    }
