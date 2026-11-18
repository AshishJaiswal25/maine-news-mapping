"""Desert map: the category rules, the blind-spot rules, and the assembled payload.

No network and no model calls. The geography is the same small fixture set the
news tests use, so Bangor, Brewer, both Lincolns, Portland and Machias.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.geo import Gazetteer
from src.geo.schemas import Municipality
from src.geo.tiger import _to_municipality
from src.news import dedup
from src.news.deserts import (
    blind_counties,
    classify,
    covered_minimum,
    dark_towns,
    deserts,
)
from src.news.store import NewsStore

BANGOR, BREWER, LINCOLN_TOWN, LINCOLN_PLT, PORTLAND, MACHIAS = (
    "2301904000",
    "2301906000",
    "2301939475",
    "2301739422",
    "2300560545",
    "2302945000",
)


def _row(geoid: str, basename: str, name: str, county: str, lsadc: str = "43") -> dict[str, Any]:
    return {
        "GEOID": geoid,
        "BASENAME": basename,
        "NAME": name,
        "COUNTY": county,
        "COUSUBCC": "T1",
        "LSADC": lsadc,
        "AREALAND": "1",
        "AREAWATER": "0",
        "INTPTLAT": "+44.8",
        "INTPTLON": "-068.7",
    }


@pytest.fixture
def municipalities() -> list[Municipality]:
    rows = [
        _row(BANGOR, "Bangor", "Bangor city", "019", "25"),
        _row(BREWER, "Brewer", "Brewer city", "019", "25"),
        _row(LINCOLN_TOWN, "Lincoln", "Lincoln town", "019"),
        _row(LINCOLN_PLT, "Lincoln", "Lincoln plantation", "017", "39"),
        _row(PORTLAND, "Portland", "Portland city", "005", "25"),
        _row(MACHIAS, "Machias", "Machias town", "029"),
        _row("2302100000", "Hibberts", "Hibberts gore", "021", "31"),
    ]
    return [_to_municipality(row) for row in rows]


@pytest.fixture
def store(tmp_path: Path) -> NewsStore:
    return NewsStore(tmp_path / "news.db")


def _story(sid: str, title: str, domain: str) -> dict[str, Any]:
    url = f"https://{domain}/2026/10/01/{sid}/"
    return {
        "id": sid,
        "url": url,
        "url_key": dedup.url_key(url),
        "domain": domain,
        "title": title,
        "published_at": "2026-10-01",
        "language": "en",
        "ingested_at": "2026-10-02T00:00:00+00:00",
    }


def _tag(store: NewsStore, group_id: str, geoid: str, topic: str) -> None:
    base = {
        "group_id": group_id,
        "status": "ok",
        "model": "test",
        "input_basis": "full_text",
        "raw": "{}",
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cost_usd": 0.0,
        "batch_id": None,
        "tagged_at": "now",
    }
    store.save_geotag(
        {**base, "scope": "local", "unresolved": None},
        [{"group_id": group_id, "geoid": geoid, "role": "primary", "name": "x", "evidence": "e"}],
    )
    store.save_topics({**base, "via": "geotag"}, topic, [])


# --- rules ----------------------------------------------------------------------------


def test_the_bar_is_about_one_civic_story_a_month() -> None:
    assert covered_minimum(15) == 1
    assert covered_minimum(31) == 2
    assert covered_minimum(90) == 3


def test_categories_follow_civic_coverage_first() -> None:
    assert classify("town", stories=9, civic=3, days=90, blind=False) == "covered"
    assert classify("town", stories=9, civic=2, days=90, blind=False) == "thin"
    assert classify("town", stories=9, civic=0, days=90, blind=False) == "civic_desert"
    assert classify("town", stories=0, civic=0, days=90, blind=False) == "news_desert"


def test_a_blind_zero_is_not_a_desert_but_blind_coverage_still_counts() -> None:
    assert classify("town", stories=0, civic=0, days=90, blind=True) == "cant_tell"
    assert classify("town", stories=4, civic=0, days=90, blind=True) == "cant_tell"
    assert classify("town", stories=4, civic=3, days=90, blind=True) == "covered"


def test_places_without_town_government_are_off_the_scale() -> None:
    assert classify("unorganized", stories=0, civic=0, days=90, blind=False) == "no_government"
    assert classify("gore", stories=0, civic=0, days=90, blind=False) == "no_government"
    assert classify("reservation", stories=0, civic=0, days=90, blind=False) == "tribal"


def test_a_county_is_blind_when_none_of_its_local_outlets_are_indexed() -> None:
    blind = blind_counties(["sunjournal.com", "www.machiasnews.com", "pressherald.com"])
    assert "001" not in blind  # Androscoggin: the Sun Journal is local
    assert "029" not in blind  # Washington: the Machias News
    assert "005" in blind  # Cumberland: the Press Herald is statewide, not local
    assert "013" in blind  # Knox


def test_a_town_is_dark_only_when_all_its_own_papers_are_missing(
    municipalities: list[Municipality],
) -> None:
    gazetteer = Gazetteer(municipalities)
    dark = dark_towns(["wabi.tv"], gazetteer)
    assert LINCOLN_TOWN in dark  # the Lincoln News is not in the index
    assert MACHIAS in dark
    assert BANGOR not in dark  # WABI is, even though other Bangor outlets are not
    assert MACHIAS not in dark_towns(["machiasnews.com"], gazetteer)


# --- payload --------------------------------------------------------------------------


def test_deserts_payload(store: NewsStore, municipalities: list[Municipality]) -> None:
    store.upsert_stories(
        [
            _story("1", "Machias select board approves budget", "machiasnews.com"),
            _story("2", "Bangor High wins the regional final", "wabi.tv"),
        ]
    )
    store.replace_groups(dedup.group_stories(store.stories()))
    _tag(store, "1", MACHIAS, "government")
    _tag(store, "2", BANGOR, "sports")
    store.set_meta("window", {"start": "2026-07-17", "end": "2026-10-14", "days": 90})
    people = {BANGOR: 32_000, BREWER: 9_600, LINCOLN_TOWN: 5_000, PORTLAND: 68_000, MACHIAS: 2_000}

    result = deserts(
        store,
        municipalities=municipalities,
        population={"estimate": "test", "population": people},
    )
    category = {geoid: place["category"] for geoid, place in result["places"].items()}

    assert category[MACHIAS] == "thin"  # one civic story in 90 days
    assert category[BANGOR] == "civic_desert"  # a sports story, nothing civic
    assert category[BREWER] == "news_desert"  # Penobscot is visible through WABI
    assert category[LINCOLN_TOWN] == "cant_tell"  # its own paper is not indexed
    assert result["places"][LINCOLN_TOWN]["blind"] == "paper"
    assert category[PORTLAND] == "cant_tell"  # no Cumberland outlet in the index
    assert result["places"][PORTLAND]["blind"] == "county"
    assert category[LINCOLN_PLT] == "cant_tell"
    assert category["2302100000"] == "no_government"

    assert result["provisional"] is False
    assert result["rule"]["covered_minimum"] == 3
    # Bangor and Brewer are deserts; Lincoln and Portland are unknown, not deserts.
    assert result["headline"]["desert_population"] == 32_000 + 9_600
    assert result["county_values"]["23019"] == round(100 * 41_600 / 41_600, 1)
    # A blind county is not shaded at all rather than shaded from what is left.
    assert "23005" not in result["county_values"]


def test_district_shares_divide_a_split_town_and_skip_what_cannot_be_seen(
    store: NewsStore, municipalities: list[Municipality]
) -> None:
    store.upsert_stories(
        [
            _story("1", "Machias select board approves budget", "machiasnews.com"),
            _story("2", "Bangor High wins the regional final", "wabi.tv"),
        ]
    )
    store.replace_groups(dedup.group_stories(store.stories()))
    _tag(store, "1", MACHIAS, "government")
    _tag(store, "2", BANGOR, "sports")
    store.set_meta("window", {"start": "2026-07-17", "end": "2026-10-14", "days": 90})
    people = {BANGOR: 32_000, BREWER: 9_600, PORTLAND: 68_000, MACHIAS: 2_000}
    districts = {
        "chambers": {
            "house": [
                {
                    "id": "H001",
                    "towns": [{"geoid": BANGOR, "share": 1.0}, {"geoid": MACHIAS, "share": 1.0}],
                },
                {
                    "id": "H002",
                    "towns": [{"geoid": BREWER, "share": 0.5}, {"geoid": PORTLAND, "share": 1.0}],
                },
                {"id": "H003", "towns": [{"geoid": PORTLAND, "share": 1.0}]},
            ],
            "senate": [
                {
                    "id": "S001",
                    "towns": [{"geoid": BREWER, "share": 0.5}, {"geoid": MACHIAS, "share": 1.0}],
                },
            ],
        }
    }

    result = deserts(
        store,
        municipalities=municipalities,
        population={"estimate": "test", "population": people},
        districts=districts,
    )
    house = result["district_values"]["house"]
    # Bangor is a civic desert; Machias, with its one civic story, is not.
    assert house["H001"] == round(100 * 32_000 / 34_000, 1)
    # Portland can't be told, so H002 is judged on its half of Brewer alone,
    # and H003, all Portland, is not shaded at all.
    assert house["H002"] == 100.0
    assert "H003" not in house
    # Half of Brewer's 9,600 residents against all 2,000 of Machias.
    assert result["district_values"]["senate"]["S001"] == round(100 * 4_800 / 6_800, 1)


def test_a_short_window_is_provisional(
    store: NewsStore, municipalities: list[Municipality]
) -> None:
    store.set_meta("window", {"start": "2026-09-30", "end": "2026-10-14", "days": 15})
    result = deserts(store, municipalities=municipalities, population={"population": {}})
    assert result["provisional"] is True
    assert result["rule"]["covered_minimum"] == 1
    # Without population the headline says so rather than reporting zero people.
    assert result["headline"]["desert_population"] is None
