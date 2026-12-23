"""News pipeline: dedup rules, gazetteer verification of tags, and the two views.

No network and no model calls. Geography is a small fixture set that includes
the ambiguous Lincoln pair, because that is where a wrong tag is easiest.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.geo import Gazetteer
from src.geo.schemas import Municipality
from src.geo.tiger import _to_municipality
from src.news import dedup, query
from src.news.geotag import resolve_tags
from src.news.outlets import is_maine_outlet, outlet_for
from src.news.pipeline import story_row, window_for
from src.news.store import NewsStore
from src.prompts.geotag_prompts import geotag_system, geotag_user, output_schema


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


ROWS = [
    _row("2301904000", "Bangor", "Bangor city", "019", "25"),
    _row("2301906000", "Brewer", "Brewer city", "019", "25"),
    _row("2301939475", "Lincoln", "Lincoln town", "019"),
    _row("2301739422", "Lincoln", "Lincoln plantation", "017", "39"),
    _row("2300560545", "Portland", "Portland city", "005", "25"),
    _row("2302945000", "Machias", "Machias town", "029"),
]


@pytest.fixture
def municipalities() -> list[Municipality]:
    return [_to_municipality(row) for row in ROWS]


@pytest.fixture
def gazetteer(municipalities: list[Municipality]) -> Gazetteer:
    return Gazetteer(municipalities)


@pytest.fixture
def store(tmp_path: Path) -> NewsStore:
    return NewsStore(tmp_path / "news.db")


def story(
    sid: str,
    title: str,
    *,
    domain: str = "bangordailynews.com",
    url: str | None = None,
    published: str = "2026-10-01",
) -> dict[str, Any]:
    url = url or f"https://{domain}/2026/10/01/{sid}/"
    return {
        "id": sid,
        "url": url,
        "url_key": dedup.url_key(url),
        "domain": domain,
        "title": title,
        "published_at": published,
        "language": "en",
        "ingested_at": "2026-10-06T00:00:00+00:00",
    }


def groups_of(rows: list[tuple[str, str, str]]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for sid, group, _ in rows:
        out.setdefault(group, set()).add(sid)
    return out


# --- dedup -------------------------------------------------------------------


def test_url_key_drops_tracking_and_www() -> None:
    assert dedup.url_key("https://www.PressHerald.com/a/b/?utm_source=x&id=3#top") == dedup.url_key(
        "http://pressherald.com/a/b?id=3"
    )


def test_same_url_merges() -> None:
    rows = dedup.group_stories(
        [
            story("1", "Bangor council votes on budget", url="https://x.com/a?utm_source=rss"),
            story("2", "Different headline entirely here", url="https://www.x.com/a"),
        ]
    )
    assert len(groups_of(rows)) == 1
    assert {reason for _, _, reason in rows} == {"canonical", "url"}


def test_same_headline_across_outlets_merges_within_window() -> None:
    rows = dedup.group_stories(
        [
            story("1", "Machias woman charged in fatal crash | Bangor Daily News"),
            story("2", "Machias woman charged in fatal crash", domain="pressherald.com"),
            story("3", "Machias woman charged in fatal crash", published="2026-09-20"),
        ]
    )
    groups = groups_of(rows)
    assert {"1", "2"} in groups.values()
    assert {"3"} in groups.values()


def test_short_recurring_headlines_do_not_merge() -> None:
    rows = dedup.group_stories([story("1", "Obituaries"), story("2", "Obituaries")])
    assert len(groups_of(rows)) == 2


def test_placeholder_headlines_do_not_merge() -> None:
    # Media Cloud records some sites' name as every page's title.
    rows = dedup.group_stories(
        [
            story(
                str(i), "The Lincoln County News", domain="lcnme.com", url=f"https://lcnme.com/{i}/"
            )
            for i in range(4)
        ]
    )
    assert len(groups_of(rows)) == 4


def test_near_identical_headlines_merge() -> None:
    rows = dedup.group_stories(
        [
            story("1", "Brewer school board approves new contract for district teachers"),
            story("2", "Brewer school board approves new contract for district's teachers"),
        ]
    )
    assert len(groups_of(rows)) == 1


def test_syndicated_body_with_new_headline_merges_on_text() -> None:
    body = " ".join(
        f"word{i} about the Bangor waterfront project and its budget" for i in range(60)
    )
    texts = {
        "1": {"status": "ok", "text": body, "chars": len(body)},
        "2": {"status": "ok", "text": body + " Staff writer contributed.", "chars": len(body) + 26},
    }
    rows = dedup.group_stories(
        [
            story("1", "Waterfront plan moves ahead"),
            story("2", "Council backs riverfront redevelopment", domain="pressherald.com"),
        ],
        texts,
    )
    assert len(groups_of(rows)) == 1
    # The copy with more clean text is the one the geotagger reads.
    assert {group for _, group, _ in rows} == {"2"}


def test_identical_paywall_stubs_do_not_merge() -> None:
    stub = "Subscribe to continue reading. " * 40
    texts = {sid: {"status": "short", "text": stub, "chars": len(stub)} for sid in ("1", "2")}
    rows = dedup.group_stories(
        [story("1", "Portland ferry schedule changes"), story("2", "Lincoln mill sale closes")],
        texts,
    )
    assert len(groups_of(rows)) == 2


# --- geotag verification ---------------------------------------------------------


def test_resolve_tags_uses_county_to_split_ambiguous_names(gazetteer: Gazetteer) -> None:
    tags, unresolved = resolve_tags(
        {
            "scope": "local",
            "places": [
                {"name": "Lincoln", "county": "Penobscot", "role": "primary", "evidence": "x"},
                {"name": "Lincoln", "county": "Oxford", "role": "mentioned", "evidence": "y"},
            ],
            "counties": [],
        },
        gazetteer,
        "g1",
    )
    assert {t["geoid"] for t in tags} == {"2301939475", "2301739422"}
    assert unresolved == []


def test_resolve_tags_rejects_wrong_county_and_unknown_names(gazetteer: Gazetteer) -> None:
    tags, unresolved = resolve_tags(
        {
            "scope": "local",
            "places": [
                {"name": "Bangor", "county": "Cumberland", "role": "primary", "evidence": ""},
                {"name": "Springfield", "county": "Penobscot", "role": "primary", "evidence": ""},
            ],
            "counties": [],
        },
        gazetteer,
        "g1",
    )
    assert tags == []
    assert [entry["why"] for entry in unresolved] == ["county_mismatch", "not_found"]


def test_resolve_tags_keeps_primary_over_mentioned_and_maps_counties(gazetteer: Gazetteer) -> None:
    tags, _ = resolve_tags(
        {
            "scope": "regional",
            "places": [
                {"name": "Bangor", "county": "Penobscot", "role": "mentioned", "evidence": "a"},
                {
                    "name": "Bangor",
                    "county": "Penobscot County",
                    "role": "primary",
                    "evidence": "b",
                },
            ],
            "counties": [{"county": "Washington", "role": "primary", "evidence": "c"}],
        },
        gazetteer,
        "g1",
    )
    by_geoid = {t["geoid"]: t for t in tags}
    assert by_geoid["2301904000"]["role"] == "primary"
    assert by_geoid["23029"]["name"] == "Washington County"


# --- prompts -------------------------------------------------------------------------


def test_system_prompt_is_stable_and_lists_every_subdivision(
    municipalities: list[Municipality],
) -> None:
    first = geotag_system(municipalities)
    assert first == geotag_system(list(reversed(municipalities)))
    assert "Lincoln | plantation | Oxford" in first
    assert "Lincoln | town | Penobscot" in first


def test_user_message_records_headline_only_basis() -> None:
    _, basis = geotag_user(
        title="T",
        outlet="foxbangor.com",
        outlet_home="Bangor",
        published_at="2026-10-01",
        text=None,
    )
    assert basis == "headline_only"


def test_output_schema_is_closed() -> None:
    schema = output_schema()
    assert schema["additionalProperties"] is False
    assert schema["properties"]["places"]["items"]["additionalProperties"] is False


# --- outlets and ingest rows -------------------------------------------------------------


def test_out_of_state_outlets_are_excluded_but_unknown_ones_kept() -> None:
    assert not is_maine_outlet("fosters.com")
    assert is_maine_outlet("www.bangordailynews.com")
    assert is_maine_outlet("some-new-weekly.com")
    assert outlet_for("www.BangorDailyNews.com") is not None


def test_story_row_requires_url_and_title() -> None:
    assert story_row({"id": 1, "url": "", "title": "x"}) is None
    row = story_row(
        {
            "id": 7,
            "url": "https://wabi.tv/a",
            "title": " Hi ",
            "media_name": "wabi.tv",
            "publish_date": "2026-10-01",
        }
    )
    assert row is not None and row["id"] == "7" and row["title"] == "Hi"


def test_window_is_inclusive_of_today() -> None:
    import datetime as dt

    start, end = window_for(7, dt.date(2026, 10, 6))
    assert (start, end) == (dt.date(2026, 9, 30), dt.date(2026, 10, 6))


# --- store and views ---------------------------------------------------------------------


def _seed(store: NewsStore, gazetteer: Gazetteer) -> None:
    store.upsert_stories(
        [
            story("1", "Bangor and Brewer agree on bridge repairs"),
            story("2", "Bangor and Brewer agree on bridge repairs", domain="pressherald.com"),
            story("3", "Machias selectboard meets", domain="machiasnews.com"),
        ]
    )
    store.replace_groups(dedup.group_stories(store.stories()))
    group_id = next(g["group_id"] for g in store.groups() if len(g["members"]) == 2)
    tags, _ = resolve_tags(
        {
            "scope": "regional",
            "places": [
                {"name": "Bangor", "county": "Penobscot", "role": "primary", "evidence": "a"},
                {"name": "Brewer", "county": "Penobscot", "role": "primary", "evidence": "b"},
            ],
            "counties": [],
        },
        gazetteer,
        group_id,
    )
    store.save_geotag(
        {
            "group_id": group_id,
            "status": "ok",
            "model": "test",
            "scope": "regional",
            "input_basis": "full_text",
            "raw": "{}",
            "unresolved": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cost_usd": 0.0,
            "batch_id": None,
            "tagged_at": "now",
        },
        tags,
    )


def test_about_view_counts_a_syndicated_story_once_per_county(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed(store, gazetteer)
    result = query.coverage(store, "about", municipalities=municipalities)
    assert result["town_values"]["2301904000"] == 1  # Bangor
    assert result["town_values"]["2301906000"] == 1  # Brewer
    assert result["town_values"]["2302945000"] == 0  # Machias: untagged, measured zero
    # Two Penobscot towns, one story: the county counts it once.
    assert result["county_values"]["23019"] == 1


def test_published_view_credits_each_story_once_to_its_first_publisher(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed(store, gazetteer)
    result = query.coverage(store, "published", municipalities=municipalities)
    # BDN and the Press Herald ran the same story the same day; BDN's copy is
    # the one Claude read, so the story counts once, in Bangor.
    assert result["town_values"]["2301904000"] == 1
    assert result["town_values"]["2300560545"] == 0
    # The Machias story was never tagged to a place, so it is not about Maine
    # as far as any count is concerned.
    assert result["town_values"]["2302945000"] == 0
    assert sum(result["town_values"].values()) == 1  # one story in view


def test_every_view_leaves_out_national_stories(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed(store, gazetteer)
    group_id = next(g["group_id"] for g in store.groups() if len(g["members"]) == 2)
    run = store.geotag_runs()[group_id]
    store.save_geotag({**run, "scope": "national"}, store.geotags())
    about = query.coverage(store, "about", municipalities=municipalities)
    published = query.coverage(store, "published", municipalities=municipalities)
    assert sum(about["town_values"].values()) == 0
    assert sum(published["town_values"].values()) == 0
    assert query.stories_for(store, "2301904000", "about")["total"] == 0


def test_stories_for_a_county_include_its_towns(store: NewsStore, gazetteer: Gazetteer) -> None:
    _seed(store, gazetteer)
    result = query.stories_for(store, "23019", "about", gazetteer=gazetteer)
    assert result["total"] == 1
    assert sorted(result["stories"][0]["outlets"]) == ["bangordailynews.com", "pressherald.com"]


# Bangor wholly in H001; Brewer split between H001 and H002; both in one Senate seat.
DISTRICTS = {
    "chambers": {
        "house": [
            {"id": "H001", "towns": [{"geoid": "2301904000"}, {"geoid": "2301906000"}]},
            {"id": "H002", "towns": [{"geoid": "2301906000"}]},
            {"id": "H003", "towns": [{"geoid": "2302945000"}]},
        ],
        "senate": [
            {"id": "S001", "towns": [{"geoid": "2301904000"}, {"geoid": "2301906000"}]},
        ],
    }
}


def test_districts_count_a_story_once_each_and_share_a_split_town(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed(store, gazetteer)
    about = query.coverage(store, "about", municipalities=municipalities, districts=DISTRICTS)
    # One story about Bangor and Brewer: once in H001, which holds both, and
    # once in H002, which holds part of Brewer.
    assert about["district_values"]["house"] == {"H001": 1, "H002": 1, "H003": 0}
    assert about["district_values"]["senate"] == {"S001": 1}
    assert about["district_breaks"]["house"] == [1]

    published = query.coverage(
        store, "published", municipalities=municipalities, districts=DISTRICTS
    )
    # Credited once, to BDN's home town Bangor, which is only in H001.
    assert published["district_values"]["house"] == {"H001": 1, "H002": 0, "H003": 0}


def test_stories_for_a_district_are_its_towns_stories(
    store: NewsStore, gazetteer: Gazetteer
) -> None:
    _seed(store, gazetteer)

    def total(geoid: str) -> int:
        return query.stories_for(store, geoid, "about", gazetteer=gazetteer, districts=DISTRICTS)[
            "total"
        ]

    assert (total("H002"), total("S001"), total("H003"), total("H099")) == (1, 1, 0, 0)


def _seed_later_bangor_story(store: NewsStore, gazetteer: Gazetteer) -> None:
    """_seed, plus a second Bangor story from the same outlet two days later."""
    _seed(store, gazetteer)
    run = next(iter(store.geotag_runs().values()))
    store.upsert_stories(
        [story("4", "Bangor council sets a budget hearing", published="2026-10-03")]
    )
    store.replace_groups(dedup.group_stories(store.stories()))
    tags, _ = resolve_tags(
        {
            "scope": "local",
            "places": [
                {"name": "Bangor", "county": "Penobscot", "role": "primary", "evidence": "c"}
            ],
            "counties": [],
        },
        gazetteer,
        "4",
    )
    store.save_geotag({**run, "group_id": "4", "scope": "local"}, tags)


def test_a_date_range_counts_only_the_stories_dated_inside_it(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed_later_bangor_story(store, gazetteer)
    bangor, brewer = "2301904000", "2301906000"

    def about(**days: str) -> dict[str, int]:
        return query.coverage(store, "about", municipalities=municipalities, **days)["town_values"]

    assert about()[bangor] == 2
    assert about(start="2026-10-03", end="2026-10-03")[bangor] == 1
    assert about(start="2026-10-03")[brewer] == 0
    # Either bound may be left out, and both are inclusive.
    assert about(end="2026-10-01") == {**about(), bangor: 1}
    assert sum(about(start="2026-10-04").values()) == 0

    published = query.coverage(
        store, "published", municipalities=municipalities, start="2026-10-02"
    )
    assert published["town_values"][bangor] == 1
    assert published["period"] == {"start": "2026-10-02", "end": None}

    later = query.stories_for(store, bangor, "about", start="2026-10-02")
    assert [row["group_id"] for row in later["stories"]] == ["4"]
    assert query.stories_for(store, "23019", "about", end="2026-09-30")["total"] == 0


def test_window_weeks_run_monday_to_sunday_and_cut_the_ends_to_the_window() -> None:
    weeks = query.window_weeks("2026-09-30", "2026-11-23")
    assert len(weeks) == 9
    assert weeks[0] == {"start": "2026-09-30", "end": "2026-10-04", "days": 5, "partial": True}
    assert weeks[1] == {"start": "2026-10-05", "end": "2026-10-11", "days": 7, "partial": False}
    assert weeks[-1] == {"start": "2026-11-23", "end": "2026-11-23", "days": 1, "partial": True}
    assert sum(week["days"] for week in weeks) == 55


def test_trend_weeks_add_up_to_the_counts_the_map_and_lists_show(
    store: NewsStore, gazetteer: Gazetteer
) -> None:
    # Stories on Thu Oct 1 (Bangor and Brewer) and Sat Oct 3 (Bangor).
    _seed_later_bangor_story(store, gazetteer)
    store.set_meta("window", {"start": "2026-09-30", "end": "2026-10-12", "days": 13})

    def weekly(geoid: str | None, view: query.View = "about") -> list[int]:
        result = query.trend(store, geoid, view, gazetteer=gazetteer, districts=DISTRICTS)
        assert result["total"] == sum(result["weeks"][i]["stories"] for i in range(3))
        return [week["stories"] for week in result["weeks"]]

    assert weekly("2301904000") == [2, 0, 0]  # Bangor
    assert weekly("2301906000") == [1, 0, 0]  # Brewer
    assert weekly("23019") == [2, 0, 0]  # Penobscot: the shared story once
    assert weekly("H002") == [1, 0, 0]  # the part of Brewer in H002
    assert weekly(None) == [2, 0, 0]  # all of Maine
    assert weekly("2302945000") == [0, 0, 0]  # Machias: never tagged
    assert weekly("2301904000", "published") == [2, 0, 0]  # both BDN's
    for geoid in ("2301904000", "23019", "H002"):
        listed = query.stories_for(store, geoid, "about", gazetteer=gazetteer, districts=DISTRICTS)
        assert sum(weekly(geoid)) == listed["total"]


def _weeks(*stories: int, partial_last: int | None = None) -> list[dict[str, Any]]:
    weeks = [{"stories": n, "partial": False} for n in stories]
    if partial_last is not None:
        weeks.append({"stories": partial_last, "partial": True})
    return weeks


def test_trend_change_compares_full_weeks_and_holds_back_on_small_numbers() -> None:
    # The day-old week is left out; four full weeks against the four before.
    change = query.trend_change(_weeks(10, 10, 10, 10, 8, 8, 8, 8, partial_last=1))
    assert change == {
        "status": "ok",
        "weeks": 4,
        "recent": 32,
        "before": 40,
        "percent": -20,
        # Eight stories either way is within chance at this size.
        "steady": True,
    }
    # Seven full weeks: three against three, the oldest left over.
    doubled = query.trend_change(_weeks(99, 5, 5, 5, 10, 10, 10))
    assert (doubled["percent"], doubled["steady"]) == (100, False)
    # The same few percent is noise for a town and a fall for the state.
    town = query.trend_change(_weeks(67, 67, 67, 63, 63, 64))
    state = query.trend_change(_weeks(786, 786, 787, 715, 715, 716))
    assert (town["percent"], town["steady"]) == (-5, True)
    assert (state["percent"], state["steady"]) == (-9, False)
    # A handful of stories is not a trend.
    few = query.trend_change(_weeks(1, 2, 1, 0, 1, 2))
    assert (few["status"], few["percent"], few["steady"]) == ("too_few", None, None)
    # Three full weeks cannot be split into two against two.
    assert query.trend_change(_weeks(10, 10, 10))["status"] == "too_short"
    # Up from nothing has no percent.
    rise = query.trend_change(_weeks(0, 0, 10, 12))
    assert (rise["status"], rise["recent"], rise["percent"]) == ("ok", 22, None)


def test_a_date_range_narrows_the_counts_beside_the_map(
    store: NewsStore, gazetteer: Gazetteer
) -> None:
    _seed_later_bangor_story(store, gazetteer)
    # Over every day, the range's counts are the window's.
    assert store.counts_between("0000-00-00", "9999-12-31") == store.counts()

    first_day = query.summary(store, "2026-10-01", "2026-10-01")
    # The syndicated story comes whole, both copies, and the untagged Machias one.
    assert first_day["counts"]["groups"] == 2
    assert first_day["counts"]["stories"] == 3
    assert first_day["counts"]["merged_copies"] == 1

    later = query.summary(store, "2026-10-02")
    assert later["counts"]["groups"] == 1
    assert later["counts"]["outlets"] == 1
    breakdown = {row["id"]: row["stories"] for row in later["breakdown"]}
    assert breakdown["on_map"] == 1
    assert sum(breakdown.values()) == later["counts"]["groups"]
    assert later["period"] == {"start": "2026-10-02", "end": None}
    assert query.summary(store)["period"] is None


def test_regrouping_drops_orphaned_tags(store: NewsStore, gazetteer: Gazetteer) -> None:
    _seed(store, gazetteer)
    assert store.geotags()
    store.replace_groups([(s["id"], s["id"], "canonical") for s in store.stories()][::-1][:1])
    remaining = {g["group_id"] for g in store.groups()}
    assert all(tag["group_id"] in remaining for tag in store.geotags())


def test_breaks_are_increasing_and_cover_the_maximum() -> None:
    bounds = query.breaks_for([1, 1, 1, 2, 3, 5, 8, 40])
    assert bounds == sorted(set(bounds))
    assert bounds[-1] == 40
    assert query.breaks_for([]) == []


def test_fit_to_budget_never_plans_past_the_cap(
    store: NewsStore, municipalities: list[Municipality], monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.news.geotag import Geotagger, PreparedRequest

    tagger = Geotagger(store, municipalities)
    requests = [PreparedRequest(str(i), f"g{i}", {}, "full_text", 100) for i in range(100)]
    # Worst case $0.02 per story.
    monkeypatch.setattr(tagger, "estimate", lambda reqs, batch=True: {"high_usd": 0.02 * len(reqs)})
    planned = len(tagger.fit_to_budget(requests, 1.0))
    assert planned >= 45 and planned * 0.02 <= 1.0
    assert tagger.fit_to_budget(requests, 0.01) == []
    # A cheap earlier batch never loosens the worst case: its cache hits are
    # no promise for the next one.
    store.set_meta("geotag_batch_cost_per_story", 0.004)
    assert len(tagger.fit_to_budget(requests, 1.0)) == planned


def test_network_links_each_outlet_copy_to_tagged_places(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed(store, gazetteer)
    graph = query.network(
        store, municipalities=municipalities, county_names={"23019": "Penobscot County"}
    )
    pairs = {(link["source"], link["target"]) for link in graph["links"]}
    # One syndicated story about Bangor and Brewer: both outlets link to both towns.
    assert ("o:bangordailynews.com", "p:2301904000") in pairs
    assert ("o:pressherald.com", "p:2301906000") in pairs
    # Untagged towns are still returned, so the interface can show deserts.
    machias = next(p for p in graph["places"] if p["geoid"] == "2302945000")
    assert machias["stories"] == 0
    assert all(link["stories"] == 1 for link in graph["links"])


def test_network_for_a_date_range_is_built_from_the_stories_inside_it(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed_later_bangor_story(store, gazetteer)
    counties = {"23019": "Penobscot County"}
    whole = query.network(store, municipalities=municipalities, county_names=counties)
    later = query.network(
        store, municipalities=municipalities, county_names=counties, start="2026-10-02"
    )
    assert len(whole["story_ids"]) == 2
    # Only the later Bangor story: one outlet, one link, one town with a story.
    assert later["story_ids"] == ["4"]
    assert [outlet["domain"] for outlet in later["outlets"]] == ["bangordailynews.com"]
    assert [(link["source"], link["target"]) for link in later["links"]] == [
        ("o:bangordailynews.com", "p:2301904000")
    ]
    stories = {place["geoid"]: place["stories"] for place in later["places"]}
    assert stories["2301904000"] == 1 and stories["2301906000"] == 0
    assert later["total_groups"] == 1
    assert sum(topic["stories"] for topic in later["topics"]) == 1
    assert later["period"] == {"start": "2026-10-02", "end": None}


def test_network_county_links_count_a_story_once_per_county(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed(store, gazetteer)
    graph = query.network(
        store, municipalities=municipalities, county_names={"23019": "Penobscot County"}
    )
    # Bangor and Brewer are both Penobscot: one county story per outlet, not two.
    bdn = [
        link
        for link in graph["county_links"]
        if link["source"] == "o:bangordailynews.com" and link["county_geoid"] == "23019"
    ]
    assert [link["stories"] for link in bdn] == [1]


def test_network_outlets_carry_their_home_town_geoid(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed(store, gazetteer)
    graph = query.network(store, municipalities=municipalities, county_names={})
    homes = {o["domain"]: o["home_geoid"] for o in graph["outlets"]}
    assert homes["bangordailynews.com"] == "2301904000"
    assert homes["machiasnews.com"] == "2302945000"


# --- topics ----------------------------------------------------------------------


def _message(answer: dict[str, Any], *, output_tokens: int = 50) -> Any:
    """A stand-in for an SDK Message carrying one structured-output answer."""
    import json
    from types import SimpleNamespace

    return SimpleNamespace(
        model="claude-opus-5-5",
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=json.dumps(answer))],
        usage=SimpleNamespace(
            input_tokens=1000,
            output_tokens=output_tokens,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        ),
    )


def test_clean_topics_enforces_the_rules_the_schema_cannot() -> None:
    from src.prompts.topic_prompts import clean_topics

    assert clean_topics({"topics": {"main": "nonsense", "also": []}}) is None
    assert clean_topics({}) is None
    main, also = clean_topics(  # type: ignore[misc]
        {
            "topics": {
                "main": "government",
                "also": [
                    "government",
                    "education",
                    "other",
                    "education",
                    "health",
                    "economy",
                    "sports",
                ],
            }
        }
    )
    assert main == "government"
    assert also == ["education", "health", "economy"]


def test_geotag_prompt_and_schema_carry_topics(municipalities: list[Municipality]) -> None:
    from src.prompts.topic_prompts import TOPIC_IDS

    system = geotag_system(municipalities)
    assert "public_safety: Emergencies and public safety" in system
    # The topic rules sit before the subdivision list, inside the cached prefix.
    assert system.index("Categories, as") < system.index("Maine county subdivisions")
    topics = output_schema()["properties"]["topics"]
    assert "topics" in output_schema()["required"]
    assert topics["additionalProperties"] is False
    assert topics["properties"]["main"]["enum"] == list(TOPIC_IDS)


def test_geotag_answer_saves_topics_without_charging_twice(
    store: NewsStore, municipalities: list[Municipality]
) -> None:
    from src.news.geotag import Geotagger, PreparedRequest

    store.upsert_stories([story("1", "Bangor school board sets budget")])
    store.replace_groups(dedup.group_stories(store.stories()))
    tagger = Geotagger(store, municipalities)
    answer = {
        "scope": "local",
        "places": [{"name": "Bangor", "county": "Penobscot", "role": "primary", "evidence": "x"}],
        "counties": [],
        "topics": {"main": "education", "also": ["government"]},
    }
    tagger._record(PreparedRequest("1", "g0", {}, "full_text", 10), _message(answer), batch_id=None)

    assert store.story_topics() == {"1": {"main": "education", "also": ["government"]}}
    run = store.topic_runs()["1"]
    assert run["via"] == "geotag" and run["status"] == "ok" and run["cost_usd"] == 0
    # The one call's cost is on the geotag run, and the ledger counts it once.
    assert store.spent_usd() == pytest.approx(store.geotag_runs()["1"]["cost_usd"])
    assert store.groups_needing_topics() == []


def test_topics_backfill_covers_only_geotagged_groups(
    store: NewsStore, gazetteer: Gazetteer
) -> None:
    from src.news.geotag import PreparedRequest
    from src.news.topics import TopicTagger

    _seed(store, gazetteer)
    tagged = next(g["group_id"] for g in store.groups() if len(g["members"]) == 2)
    # The Machias story is not geotagged yet: the geotag call will classify it.
    assert store.groups_needing_topics() == [tagged]

    tagger = TopicTagger(store)
    assert [r.group_id for r in tagger.prepare()] == [tagged]
    tagger._record(
        PreparedRequest(tagged, "g0", {}, "full_text", 10),
        _message({"topics": {"main": "transportation", "also": []}}),
        batch_id=None,
    )
    assert store.story_topics()[tagged]["main"] == "transportation"
    assert store.groups_needing_topics() == []
    # A topics-only call is billed on its own run, and the shared ledger sees it.
    cost = store.topic_runs()[tagged]["cost_usd"]
    assert cost > 0 and store.spent_usd() == pytest.approx(cost)


def test_topic_and_geotag_batches_keep_separate_state(
    store: NewsStore, municipalities: list[Municipality]
) -> None:
    from src.news.geotag import Geotagger
    from src.news.topics import TopicTagger

    store.set_meta("topics_batch", {"id": "b1", "requests": {}})
    assert TopicTagger(store).pending_batch() == {"id": "b1", "requests": {}}
    assert Geotagger(store, municipalities).pending_batch() is None


def test_regrouping_drops_topics_of_vanished_groups(store: NewsStore, gazetteer: Gazetteer) -> None:
    _seed(store, gazetteer)
    tagged = next(g["group_id"] for g in store.groups() if len(g["members"]) == 2)
    store.save_topics(
        {
            "group_id": tagged,
            "status": "ok",
            "via": "topics",
            "model": "test",
            "input_basis": "full_text",
            "raw": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cost_usd": 0.0,
            "batch_id": None,
            "tagged_at": "now",
        },
        "transportation",
        [],
    )
    store.replace_groups([("3", "3", "canonical")])
    assert store.story_topics() == {} and store.topic_runs() == {}


def test_network_splits_links_by_main_topic_and_counts_outlet_topics_once(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    _seed(store, gazetteer)
    names = {"23019": "Penobscot County"}
    before = query.network(store, municipalities=municipalities, county_names=names)
    # Geotagged before topics: shown as unclassified, never silently dropped.
    assert {link["topic"] for link in before["links"]} == {query.UNCLASSIFIED}
    assert before["topics"][-1]["id"] == query.UNCLASSIFIED

    tagged = next(g["group_id"] for g in store.groups() if len(g["members"]) == 2)
    store.save_topics(
        {
            "group_id": tagged,
            "status": "ok",
            "via": "topics",
            "model": "test",
            "input_basis": "full_text",
            "raw": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cost_usd": 0.0,
            "batch_id": None,
            "tagged_at": "now",
        },
        "transportation",
        ["government"],
    )
    graph = query.network(store, municipalities=municipalities, county_names=names)
    assert {link["topic"] for link in graph["links"]} == {"transportation"}
    assert all(t["id"] != query.UNCLASSIFIED for t in graph["topics"])
    by_id = {t["id"]: t["stories"] for t in graph["topics"]}
    assert by_id["transportation"] == 1 and by_id["government"] == 0
    # The story is about Bangor and Brewer, but each outlet ran it once.
    bdn = [r for r in graph["outlet_topics"] if r["source"] == "o:bangordailynews.com"]
    assert bdn == [
        {
            "source": "o:bangordailynews.com",
            "topic": "transportation",
            "scope": "regional",
            "stories": 1,
        }
    ]


def test_story_payload_carries_topics(store: NewsStore, gazetteer: Gazetteer) -> None:
    _seed(store, gazetteer)
    result = query.stories_for(store, "2301904000", "about", gazetteer=gazetteer)
    assert result["stories"][0]["topic"] is None
    assert result["stories"][0]["also_topics"] == []


def test_export_writes_joinable_tables_without_article_text(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality], tmp_path: Path
) -> None:
    import csv

    from src.news.export import export_csv

    _seed(store, gazetteer)
    store.save_text(
        {
            "story_id": "1",
            "status": "ok",
            "source": "url",
            "http_status": 200,
            "text": "SECRET PUBLISHER TEXT",
            "chars": 21,
            "detail": None,
            "fetched_at": "now",
        }
    )
    counts = export_csv(store, tmp_path, municipalities, districts=DISTRICTS)
    # The seeded stories have no topics yet, so the topic summary has no rows.
    assert counts == {
        "stories.csv": 2,
        "story_places.csv": 2,
        "story_copies.csv": 3,
        "outlet_topics.csv": 0,
    }

    for name in counts:
        assert "SECRET PUBLISHER TEXT" not in (tmp_path / name).read_text(encoding="utf-8-sig")

    with (tmp_path / "stories.csv").open(encoding="utf-8-sig") as handle:
        stories = {row["story_id"]: row for row in csv.DictReader(handle)}
    syndicated = next(row for row in stories.values() if row["copies"] == "2")
    assert syndicated["primary_places"] == "Bangor city; Brewer city"
    assert syndicated["counties"] == "Penobscot County"
    # Bangor is in House 1; Brewer is split between 1 and 2; both in Senate 1.
    assert (syndicated["house_districts"], syndicated["senate_districts"]) == ("1; 2", "1")
    assert syndicated["topic_status"] == "not_classified"

    with (tmp_path / "story_places.csv").open(encoding="utf-8-sig") as handle:
        places = {row["place"]: row for row in csv.DictReader(handle)}
    assert places["Bangor city"]["house_districts"] == "1"
    assert places["Brewer city"]["house_districts"] == "1; 2"
    assert stories["3"]["geotag_status"] == "not_tagged"

    with (tmp_path / "story_copies.csv").open(encoding="utf-8-sig") as handle:
        copies = {row["copy_id"]: row for row in csv.DictReader(handle)}
    assert copies["1"]["text_status"] == "ok" and copies["2"]["text_status"] == "not_fetched"


def test_archive_keeps_each_day_with_its_text_and_days_the_window_left(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality], tmp_path: Path
) -> None:
    import csv
    import datetime as dt
    import json

    from src.news.archive import write_archive

    _seed_later_bangor_story(store, gazetteer)
    store.save_text(
        {
            "story_id": "1",
            "status": "ok",
            "source": "url",
            "http_status": 200,
            "text": "Bangor and Brewer agreed on Tuesday.",
            "chars": 36,
            "detail": None,
            "fetched_at": "now",
        }
    )
    out = tmp_path / "archive"
    # A day the window has already rolled past, archived by an earlier run.
    (out / "articles").mkdir(parents=True)
    kept = {
        "id": "0",
        "story_id": "0",
        "outlet": "a.com",
        "places": [],
        "also_topics": [],
        "text": "x",
    }
    (out / "articles" / "2026-09-01.jsonl").write_text(json.dumps(kept) + "\n", encoding="utf-8")

    totals = write_archive(
        store, out, municipalities, today=dt.date(2026, 10, 6), districts=DISTRICTS
    )
    assert sorted(p.name for p in (out / "articles").iterdir()) == [
        "2026-09-01.jsonl",
        "2026-10-01.jsonl",
        "2026-10-03.jsonl",
    ]
    assert totals["articles"] == 5 and totals["with_text"] == 2 and totals["window_days"] == 2

    day = [json.loads(line) for line in (out / "articles" / "2026-10-01.jsonl").open()]
    assert [row["id"] for row in day] == ["1", "2", "3"]
    first, copy = day[0], day[1]
    assert first["text"] == "Bangor and Brewer agreed on Tuesday." and first["text_status"] == "ok"
    assert copy["text"] is None and copy["text_status"] == "not_fetched"
    assert first["story_id"] == copy["story_id"] and first["scope"] == "regional"
    assert [p["name"] for p in first["places"]] == ["Bangor city", "Brewer city"]
    assert [p["house_districts"] for p in first["places"]] == [[1], [1, 2]]
    assert (first["house_districts"], first["senate_districts"]) == ([1, 2], [1])

    # The spreadsheet rows carry no text, the kept day included.
    sheets = {p.name: p.read_text(encoding="utf-8-sig") for p in (out / "metadata").iterdir()}
    assert sorted(sheets) == ["2026-09.csv", "2026-10.csv"]
    assert all("agreed on Tuesday" not in sheet for sheet in sheets.values())
    rows = list(csv.DictReader(sheets["2026-10.csv"].splitlines()))
    assert rows[0]["primary_places"] == "Bangor city; Brewer city"
    assert (rows[0]["house_districts"], rows[0]["senate_districts"]) == ("1; 2", "1")
    # The kept day was written before districts existed, and says none.
    kept_row = next(csv.DictReader(sheets["2026-09.csv"].splitlines()))
    assert kept_row["house_districts"] == ""
    assert "| Articles | 5 |" in (out / "README.md").read_text(encoding="utf-8")


# --- Ask over the news window ------------------------------------------------------


@pytest.fixture
def news_fetch(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality], monkeypatch
) -> Any:
    """The news fetches, reading the seeded store and the fixture towns."""
    from src.query import news_fetches

    _seed(store, gazetteer)
    store.set_meta("window", {"start": "2026-09-30", "end": "2026-10-06", "days": 7})
    tagged = next(g["group_id"] for g in store.groups() if len(g["members"]) == 2)
    store.save_topics(
        {
            "group_id": tagged,
            "status": "ok",
            "via": "geotag",
            "model": "test",
            "input_basis": "full_text",
            "raw": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cost_usd": 0.0,
            "batch_id": None,
            "tagged_at": "now",
        },
        "transportation",
        [],
    )
    monkeypatch.setattr(news_fetches, "_municipalities", lambda: municipalities)
    monkeypatch.setattr(news_fetches, "open_news_store", lambda: store)
    return news_fetches


def test_ask_ranking_draws_the_measured_counts(news_fetch: Any, store: NewsStore) -> None:
    rows, note, spec = news_fetch.news_place_ranking(store, order="most")
    assert {r["place"] for r in rows} == {"Bangor", "Brewer"}
    assert rows[0]["main_topics"] == "Transport 1"
    assert "Sep 30 and Oct 6, 2026" in note
    # The map is every town, zeros included, drawn as measured quiet zeros.
    assert spec.kind == "choropleth" and spec.legend.complete
    assert spec.renderer.zero_style == "quiet"
    assert spec.layer.values["2302945000"] == 0
    assert spec.layer.county_values["23019"] == 1  # one story, though it names two towns


def test_ask_towns_without_a_story_are_not_called_deserts(
    news_fetch: Any, store: NewsStore
) -> None:
    rows, note, _ = news_fetch.news_place_ranking(store, order="none", county="Washington")
    assert [r["place"] for r in rows] == ["Machias"]
    assert "not a list of news deserts" in note
    # "Washington" in a county argument is the county, not Washington town.
    _, bad, _ = news_fetch.news_place_ranking(store, order="none", county="Nowhere")
    assert "is not a Maine county" in bad


def test_ask_stories_filter_by_county_topic_and_keep_evidence(
    news_fetch: Any, store: NewsStore
) -> None:
    rows, note, _ = news_fetch.news_stories(store, place="Penobscot County", topic="transport")
    assert len(rows) == 1 and rows[0]["evidence"] in {"a", "b"}
    assert rows[0]["topic"] == "Transportation"
    empty, note, _ = news_fetch.news_stories(store, place="Machias")
    assert empty == [] and "not about all Maine news" in note
    _, bad, _ = news_fetch.news_stories(store, topic="astrology")
    assert bad.startswith("Unknown topic")


def test_ask_outlet_detail_maps_where_it_wrote(news_fetch: Any, store: NewsStore) -> None:
    rows, _, spec = news_fetch.news_outlet_topics(store, outlet="pressherald")
    assert rows == [
        {"outlet": "pressherald.com", "topic": "Transportation", "stories": 1, "share": "100%"}
    ]
    assert spec.layer.values["2301906000"] == 1
    _, note, _ = news_fetch.news_outlet_topics(store, outlet="nytimes")
    assert "No outlet matching" in note


def test_ask_answer_from_news_carries_the_window_caveat(news_fetch: Any) -> None:
    from types import SimpleNamespace

    from src.query.agent import QueryAgent, _ModelAnswer
    from src.query.schemas import FetchRecord

    agent = object.__new__(QueryAgent)
    agent.store = SimpleNamespace(  # type: ignore[assignment]
        survey_coverage=lambda: SimpleNamespace(
            is_empty=True,
            scopes=[],
            last_surveyed_at=None,
            outlets_in_registry=0,
            pending_review=0,
        )
    )
    _, _, spec = news_fetch.news_place_ranking(news_fetch.open_news_store())
    records = [FetchRecord(fetch="news_place_ranking", row_count=2)]
    answer = agent._assemble(_ModelAnswer(text="x"), records, [{"place": "Bangor"}], [spec])
    assert answer.map_spec.kind == "choropleth"
    # A statewide ranking names no place, so the map stays on all of Maine.
    assert answer.focus == []
    assert "Sep 30 to Oct 6, 2026" in answer.survey_note.caveat
    assert "No area has been surveyed" not in answer.survey_note.caveat
    # A registry-only answer keeps the registry's own caveat.
    registry = agent._survey_note([FetchRecord(fetch="registry_summary")])
    assert "registry is empty" in registry.caveat


def test_ask_focus_is_the_places_the_fetches_were_scoped_to(news_fetch: Any) -> None:
    focus = news_fetch.place_focus
    # A town by any fetch's place argument, a county by its county argument.
    assert focus([{"place": "Bangor"}]) == ["2301904000"]
    assert focus([{"municipality": "Machias", "days": 30}]) == ["2302945000"]
    assert focus([{"county": "Hancock"}]) == ["23009"]
    assert focus([{"place": "Penobscot County"}]) == ["23019"]
    # Several fetches: each place once, in the order asked.
    assert focus([{"place": "Brewer"}, {"place": "Bangor"}, {"place": "brewer"}]) == [
        "2301906000",
        "2301904000",
    ]
    # Statewide and unknown places give nothing to zoom to.
    assert focus([{}, {"topic": "health"}, {"place": None}]) == []
    assert focus([{"place": "Atlantis"}, {"county": "Narnia"}]) == []


def test_ask_focus_places_carry_the_maps_name_and_count(news_fetch: Any) -> None:
    places = news_fetch.focus_places([{"place": "Brewer"}, {"county": "Penobscot"}])
    assert [p["geoid"] for p in places] == ["2301906000", "23019"]
    assert [p["name"] for p in places] == ["Brewer", "Penobscot County"]
    # The same counts the News map draws.
    from src.news import query as news_query

    cov = news_query.coverage(
        news_fetch.open_news_store(), "about", municipalities=news_fetch._municipalities()
    )
    assert places[0]["stories"] == cov["town_values"]["2301906000"]
    assert places[1]["stories"] == cov["county_values"]["23019"]
    assert news_fetch.focus_places([{"topic": "health"}]) == []


# --- Ask: comparing places ---------------------------------------------------------

# With shares, names and residents, as the real crosswalk has them. Brewer is
# split: 40% of its residents in H001, 60% in H002.
COMPARE_DISTRICTS = {
    "chambers": {
        "house": [
            {
                "id": "H001",
                "number": 1,
                "name": "House District 1",
                "population": 34000,
                "towns": [
                    {"geoid": "2301904000", "population": 30000, "share": 1.0},
                    {"geoid": "2301906000", "population": 4000, "share": 0.4},
                ],
            },
            {
                "id": "H002",
                "number": 2,
                "name": "House District 2",
                "population": 6000,
                "towns": [{"geoid": "2301906000", "population": 6000, "share": 0.6}],
            },
            {
                "id": "H003",
                "number": 3,
                "name": "House District 3",
                "population": 2000,
                "towns": [{"geoid": "2302945000", "population": 2000, "share": 1.0}],
            },
        ],
        "senate": [
            {
                "id": "S001",
                "number": 1,
                "name": "Senate District 1",
                "population": 40000,
                "towns": [
                    {"geoid": "2301904000", "population": 30000, "share": 1.0},
                    {"geoid": "2301906000", "population": 10000, "share": 1.0},
                ],
            }
        ],
    }
}
COMPARE_PEOPLE = {
    "estimate": "Test estimates",
    "population": {
        "2301904000": 30000,
        "2301906000": 10000,
        "2301939475": 5000,
        "2301739422": 100,
        "2300560545": 70000,
        "2302945000": 2000,
    },
}


@pytest.fixture
def compare_fetch(
    store: NewsStore,
    gazetteer: Gazetteer,
    municipalities: list[Municipality],
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """The news fetches over two Bangor stories (one shared with Brewer), with
    districts and residents loaded."""
    from src.geo import GeoStore
    from src.query import news_fetches

    _seed_later_bangor_story(store, gazetteer)
    store.set_meta("window", {"start": "2026-09-30", "end": "2026-10-12", "days": 13})
    shared = next(g["group_id"] for g in store.groups() if len(g["members"]) == 2)
    store.save_topics(
        {
            "group_id": shared,
            "status": "ok",
            "via": "geotag",
            "model": "test",
            "input_basis": "full_text",
            "raw": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cost_usd": 0.0,
            "batch_id": None,
            "tagged_at": "now",
        },
        "transportation",
        [],
    )
    monkeypatch.setattr(news_fetches, "_municipalities", lambda: municipalities)
    monkeypatch.setattr(news_fetches, "open_news_store", lambda: store)
    monkeypatch.setattr(GeoStore, "read_districts", lambda self: COMPARE_DISTRICTS)
    monkeypatch.setattr(GeoStore, "read_population", lambda self: COMPARE_PEOPLE)
    monkeypatch.setattr(GeoStore, "read_municipalities", lambda self: municipalities)
    return news_fetches


def test_compare_counts_agree_with_the_map_and_the_story_lists(
    compare_fetch: Any, store: NewsStore, gazetteer: Gazetteer
) -> None:
    rows, note, spec, comparison = compare_fetch.news_compare_places(
        store, regions=[{"places": ["Bangor"]}, {"places": ["Brewer"]}]
    )
    assert [(r["place"], r["stories"], r["population"]) for r in rows] == [
        ("Bangor", 2, 30000),
        ("Brewer", 1, 10000),
    ]
    for row, geoid in zip(rows, ("2301904000", "2301906000"), strict=True):
        listed = query.stories_for(
            store, geoid, "about", gazetteer=gazetteer, districts=COMPARE_DISTRICTS
        )
        assert row["stories"] == listed["total"]
    assert rows[0]["per_10k_residents"] == 0.7 and rows[1]["per_10k_residents"] == 1.0
    assert rows[0]["published_by_outlets_based_here"] == 2  # both BDN's, from Bangor
    assert "1 of those stories were about both" in note

    charts = {chart.id: chart for chart in comparison.charts}
    assert [s.values for s in charts["stories"].series] == [[2], [1]]
    # One story of Bangor's two was about transport; Brewer's only one was.
    topics = charts["topics"]
    assert topics.categories == ["Transportation"]
    assert [s.values for s in topics.series] == [[50.0], [100.0]]
    # The window holds a single full week, too few for a line.
    assert "weekly" not in charts
    # Two towns: each has one desert category, so there is no share chart.
    assert "deserts" not in charts
    assert [r.key for r in comparison.regions] == ["r1", "r2"]
    assert spec.level == "town" and spec.layer.categories == {
        "2301904000": "r1",
        "2301906000": "r2",
    }


def test_compare_reads_districts_groups_and_all_of_maine(
    compare_fetch: Any, store: NewsStore
) -> None:
    rows, note, spec, comparison = compare_fetch.news_compare_places(
        store,
        regions=[
            {"places": ["HD 2"]},
            {"places": ["Penobscot County"]},
            {"name": "Bangor and Machias", "places": ["Bangor", "Machias"]},
            {"places": ["Maine"]},
        ],
    )
    by_place = {row["place"]: row for row in rows}
    # H002 holds part of Brewer, so it has the Brewer story; its 6,000
    # residents are its share of Brewer, and per resident is over all of Brewer.
    h002 = by_place["House District 2"]
    assert (h002["kind"], h002["stories"], h002["population"]) == ("House district", 1, 6000)
    assert h002["per_10k_residents"] == 1.0
    # The county holds its towns' stories, each once.
    assert by_place["Penobscot County"]["stories"] == 2
    group = by_place["Bangor and Machias"]
    assert (group["kind"], group["made_of"], group["population"]) == (
        "group of places",
        "Bangor, Machias",
        32000,
    )
    assert by_place["All of Maine"]["stories"] == 2
    assert [r.key for r in comparison.regions] == ["r1", "r2", "r3", "maine"]
    assert "split town counts in each of its districts" in note

    # One map: the most specific part wins a town, and all of Maine is not drawn.
    layer = spec.layer
    assert layer.categories == {
        "2301904000": "r3",  # Bangor, by name in the group
        "2302945000": "r3",  # Machias
        "2301906000": "r1",  # Brewer, through H002
        "2301939475": "r2",  # Lincoln, the rest of Penobscot
    }
    assert layer.county_categories == {"23019": "r2"}
    assert layer.district_categories == {"house": {"H002": "r1"}}
    assert spec.level == "town"
    assert [r.key for r in spec.regions] == ["r1", "r2", "r3"]

    # Districts alone switch the map to their chamber.
    *_, district_spec, _ = compare_fetch.news_compare_places(
        store, regions=[{"places": ["House District 1"]}, {"places": ["house district 3"]}]
    )
    assert district_spec.level == "house"
    *_, county_spec, _ = compare_fetch.news_compare_places(
        store, regions=[{"places": ["Penobscot County"]}, {"places": ["Washington County"]}]
    )
    assert county_spec.level == "county"


def test_the_rest_of_maine_is_what_the_other_regions_leave(
    compare_fetch: Any, store: NewsStore
) -> None:
    rows, note, spec, comparison = compare_fetch.news_compare_places(
        store, regions=[{"places": ["Bangor"]}, {"places": ["the rest of Maine"]}]
    )
    bangor, rest = rows
    # The bridge story names Brewer too, so it is in both; the budget story is
    # Bangor's alone. Bangor plus the rest, less the shared one, is the state.
    assert (bangor["stories"], rest["stories"]) == (2, 1)
    assert "1 of those stories were about both" in note
    *_, whole = compare_fetch.news_compare_places(
        store, regions=[{"places": ["Bangor"]}, {"places": ["Maine"]}]
    )
    assert bangor["stories"] + rest["stories"] - 1 == whole.regions[1].stories
    assert (rest["kind"], rest["population"]) == ("rest of Maine", 117100 - 30000)
    assert [r.key for r in comparison.regions] == ["r1", "maine"]
    assert [r.key for r in spec.regions] == ["r1"]  # the rest is not drawn

    # Beside a district holding part of Brewer, the rest keeps Brewer's other
    # residents, but not its stories, which the district holds.
    rows, *_ = compare_fetch.news_compare_places(
        store, regions=[{"places": ["HD 2"]}, {"places": ["rest of the state"]}]
    )
    rest = rows[1]
    assert (rest["stories"], rest["population"]) == (2, 117100 - 6000)
    assert rest["per_10k_residents"] == round(10_000 * 2 / (117100 - 10000), 1)


def test_compare_refuses_names_it_cannot_read(compare_fetch: Any, store: NewsStore) -> None:
    def note_for(*places: str) -> str:
        rows, note, spec, comparison = compare_fetch.news_compare_places(
            store, regions=[{"places": [place]} for place in places]
        )
        assert rows == [] and spec is None and comparison is None
        return note

    assert "House or a Senate district" in note_for("District 2", "Bangor")
    assert "no House District 9" in note_for("House District 9", "Bangor")
    assert "Atlantis" in note_for("Atlantis", "Bangor")
    assert "two to 4 regions" in note_for("Bangor")
    assert "only once" in note_for("Maine", "the state", "Bangor")
    assert "only once" in note_for("Maine", "the rest of Maine", "Bangor")
    _, bad, _, _ = compare_fetch.news_compare_places(
        store, regions=[{"places": ["Bangor"]}, {"places": ["Brewer"]}], topic="astrology"
    )
    assert bad.startswith("Unknown topic")


def test_compare_weekly_chart_goes_per_resident_when_sizes_differ(
    compare_fetch: Any, store: NewsStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.news import compare

    # Two full weeks: Mon Sep 28 to Sun Oct 4, and Oct 5 to 11.
    store.set_meta("window", {"start": "2026-09-28", "end": "2026-10-11", "days": 14})
    regions = [{"places": ["Bangor"]}, {"places": ["Brewer"]}]

    def weekly() -> Any:
        *_, comparison = compare_fetch.news_compare_places(store, regions=regions)
        return next(chart for chart in comparison.charts if chart.id == "weekly")

    counts = weekly()
    assert (counts.unit, counts.categories) == ("stories", ["2026-09-28", "2026-10-05"])
    assert [s.values for s in counts.series] == [[2, 0], [1, 0]]
    # Bangor runs to twice Brewer's stories; past the ratio, both go per resident.
    monkeypatch.setattr(compare, "SCALE_RATIO", 1.5)
    rates = weekly()
    assert rates.unit == "stories per 10,000 residents"
    assert [s.values for s in rates.series] == [[0.7, 0.0], [1.0, 0.0]]


def test_compare_by_topic_counts_only_that_topic(compare_fetch: Any, store: NewsStore) -> None:
    rows, note, _, comparison = compare_fetch.news_compare_places(
        store, regions=[{"places": ["Bangor"]}, {"places": ["Brewer"]}], topic="transport"
    )
    assert [row["stories"] for row in rows] == [1, 1]
    assert "main topic Transportation" in note
    assert comparison.topic == "Transportation"
    assert "topics" not in {chart.id for chart in comparison.charts}


def test_compare_answer_shows_the_charts_the_model_picked(compare_fetch: Any) -> None:
    from types import SimpleNamespace
    from typing import get_args

    from src.news import compare
    from src.query import schemas
    from src.query.agent import QueryAgent, _ModelAnswer

    assert get_args(schemas.ChartId) == compare.CHART_IDS

    agent = object.__new__(QueryAgent)
    agent.store = SimpleNamespace(  # type: ignore[assignment]
        survey_coverage=lambda: SimpleNamespace(
            is_empty=True, scopes=[], last_surveyed_at=None, outlets_in_registry=0, pending_review=0
        )
    )
    records: list[Any] = []
    maps: list[Any] = []
    comparisons: list[Any] = []
    tools = {tool.name: tool for tool in agent._build_tools(records, maps, comparisons)}
    out = tools["news_compare_places"].invoke(
        {"regions": [{"places": ["Bangor"]}, {"name": "Rest", "places": ["Brewer", "Machias"]}]}
    )
    assert len(out["rows"]) == 2
    # The recorded arguments are plain data, which the place chips read.
    assert records[0].arguments["regions"][1] == {"name": "Rest", "places": ["Brewer", "Machias"]}

    def shown(*charts: str) -> list[str]:
        model_answer = _ModelAnswer(text="x", charts=list(charts))
        answer = agent._assemble(model_answer, records, out["rows"], maps, comparisons)
        assert answer.comparison is not None and answer.map_spec.renderer.type == "regions"
        return answer.comparison.shown

    # Repeats are dropped and a chart the numbers cannot support is skipped.
    assert shown("topics", "stories", "topics", "weekly") == ["topics", "stories"]
    # Nothing picked: the default set, as far as it is available.
    assert shown() == ["stories", "per_resident", "topics"]
    focus = compare_fetch.focus_places([record.arguments for record in records])
    assert [p["name"] for p in focus] == ["Bangor", "Brewer", "Machias"]
    assert compare_fetch.place_focus(
        [{"regions": [{"places": ["HD 2"]}, {"places": ["Maine"]}]}]
    ) == ["H002"]


# --- rolling window ------------------------------------------------------------------


def test_plan_fetch_takes_complete_days_once() -> None:
    import datetime as dt

    from src.news.pipeline import plan_fetch

    d = dt.date
    # No previous run: the whole window, ending yesterday.
    assert plan_fetch(d(2026, 10, 10), 31, None) == (d(2026, 9, 9), d(2026, 9, 9), d(2026, 10, 9))
    # Oct 1 to 7 stored, run on Oct 8: Oct 8 is not over yet, so nothing to fetch.
    assert plan_fetch(d(2026, 10, 8), 31, d(2026, 10, 7))[1:] == (d(2026, 10, 8), d(2026, 10, 7))
    # Run on Oct 9: just Oct 8.
    assert plan_fetch(d(2026, 10, 9), 31, d(2026, 10, 7))[1:] == (d(2026, 10, 8), d(2026, 10, 8))
    # Two missed runs are made up together.
    assert plan_fetch(d(2026, 10, 12), 31, d(2026, 10, 9))[1:] == (d(2026, 10, 10), d(2026, 10, 11))
    # After a long gap, never reach back past the window.
    assert plan_fetch(d(2026, 12, 2), 31, d(2026, 10, 6))[1] == d(2026, 11, 1)


def test_window_grows_from_the_first_story_then_rolls(
    store: NewsStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime as real_dt
    from types import SimpleNamespace

    from src.news import pipeline

    def days(first: real_dt.date, last: real_dt.date) -> list[dict[str, Any]]:
        out, day = [], first
        while day <= last:
            out.append(
                {
                    "id": day.isoformat(),
                    "url": f"https://www.bangordailynews.com/{day.isoformat()}/story/",
                    "title": f"Bangor council meets on {day.isoformat()}",
                    "media_name": "bangordailynews.com",
                    "publish_date": day.isoformat(),
                }
            )
            day += real_dt.timedelta(days=1)
        return out

    asked: list[tuple[real_dt.date, real_dt.date]] = []

    def run(today: real_dt.date) -> dict[str, Any]:
        class Today(real_dt.date):
            @classmethod
            def today(cls) -> real_dt.date:  # type: ignore[override]
                return today

        monkeypatch.setattr(
            pipeline,
            "dt",
            SimpleNamespace(date=Today, datetime=real_dt.datetime, timedelta=real_dt.timedelta),
        )

        def fake_window(start: real_dt.date, end: real_dt.date) -> list[dict[str, Any]]:
            asked.append((start, end))
            return days(start, end)

        monkeypatch.setattr(pipeline.mediacloud, "iter_window", fake_window)
        return pipeline.ingest(store, days=31)

    d = real_dt.date
    run(d(2026, 10, 1))  # an empty database fetches the whole window, to yesterday
    assert asked[-1] == (d(2026, 8, 31), d(2026, 9, 30))
    store.prune_before("2026-09-30")  # as though collection had started on Sep 30

    grown = run(d(2026, 10, 9))  # the Oct 9 run adds Oct 1 to 8, complete days only
    assert asked[-1] == (d(2026, 10, 1), d(2026, 10, 8))
    assert grown["window"]["start"] == "2026-09-30" and grown["window"]["end"] == "2026-10-08"
    assert grown["added"] == 8 and grown["pruned"] == 0

    calls = len(asked)
    again = run(d(2026, 10, 9))  # a second run the same day finds nothing new
    assert len(asked) == calls and again["fetched"] is None and again["added"] == 0

    full = run(d(2026, 10, 31))  # Sep 30 to Oct 30: the window is full
    assert full["window"]["start"] == "2026-09-30" and full["window"]["end"] == "2026-10-30"
    assert full["window"]["days"] == 31

    rolled = run(d(2026, 11, 2))  # Oct 31 and Nov 1 added, Sep 30 and Oct 1 dropped
    assert asked[-1] == (d(2026, 10, 31), d(2026, 11, 1))
    assert rolled["window"]["start"] == "2026-10-02" and rolled["window"]["days"] == 31
    assert rolled["pruned"] == 2


def test_a_part_day_from_an_older_run_is_fetched_again(
    store: NewsStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime as real_dt
    from types import SimpleNamespace

    from src.news import pipeline

    store.upsert_stories([story("1", "Bangor council meets", published="2026-10-10")])
    store.set_meta("window", {"start": "2026-10-10", "end": "2026-10-10", "days": 1})
    store.set_meta("ingested_at", "2026-10-10T22:13:00+00:00")  # ran during Oct 10

    class Today(real_dt.date):
        @classmethod
        def today(cls) -> real_dt.date:  # type: ignore[override]
            return real_dt.date(2026, 10, 11)

    monkeypatch.setattr(
        pipeline,
        "dt",
        SimpleNamespace(date=Today, datetime=real_dt.datetime, timedelta=real_dt.timedelta),
    )
    asked: list[tuple[real_dt.date, real_dt.date]] = []
    monkeypatch.setattr(
        pipeline.mediacloud, "iter_window", lambda start, end: asked.append((start, end)) or []
    )
    pipeline.ingest(store, days=31)
    assert asked == [(real_dt.date(2026, 10, 10), real_dt.date(2026, 10, 10))]


def test_spend_cap_counts_only_this_month(store: NewsStore) -> None:
    from datetime import UTC, datetime

    this_month = datetime.now(UTC).strftime("%Y-%m")
    store.add_spend(4.0, month="2020-01")
    store.add_spend(1.5)
    assert store.spent_this_month() == pytest.approx(1.5)
    assert store.spent_usd() == pytest.approx(5.5)  # the lifetime ledger keeps everything
    assert store.get_meta("spend_by_month")[this_month] == pytest.approx(1.5)


def test_one_hour_cache_writes_bill_at_twice_the_input_rate() -> None:
    from types import SimpleNamespace

    from src.news.geotag import _cost

    usage = SimpleNamespace(
        input_tokens=0,
        output_tokens=0,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=1_000_000,
        cache_creation=SimpleNamespace(
            ephemeral_5m_input_tokens=0, ephemeral_1h_input_tokens=1_000_000
        ),
    )
    cost, *_ = _cost(usage, "claude-opus-5-5", batch=False)
    assert cost == pytest.approx(8.0)  # $4 input x 2
    # Without the breakdown, a write here is taken to be the 1-hour kind.
    usage.cache_creation = None
    assert _cost(usage, "claude-opus-5-5", batch=True)[0] == pytest.approx(4.0)


def test_ask_desert_status_uses_the_map_rule(
    news_fetch: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("src.news.deserts.GeoStore.read_population", lambda self: None)
    store = news_fetch.open_news_store()

    rows, note, spec = news_fetch.news_desert_status(store)
    by_category = {row["category"]: row["places"] for row in rows}
    # Machias's own paper is indexed, so its zero is a finding; the Penobscot,
    # Oxford and Cumberland places have no local outlet in the index.
    assert by_category["News desert"] == 1
    assert by_category["Can't tell"] == 5
    assert "Provisional" in note and spec is None

    rows, note, _ = news_fetch.news_desert_status(store, category="desert")
    assert [row["place"] for row in rows] == ["Machias"]
    assert "1 places" not in note

    _, bad, _ = news_fetch.news_desert_status(store, category="swamp")
    assert "Unknown category" in bad


def test_display_names_drop_the_form_unless_two_places_share_a_name(
    municipalities: list[Municipality],
) -> None:
    from src.geo.gazetteer import display_names

    names = display_names(municipalities)
    assert names["2300560545"] == "Portland"
    assert names["2301904000"] == "Bangor"
    # Two Lincolns: the form is what tells them apart.
    assert names["2301939475"] == "Lincoln town"
    assert names["2301739422"] == "Lincoln plantation"


def test_ask_top_n_map_colours_only_the_towns_in_the_answer(
    news_fetch: Any, store: NewsStore
) -> None:
    # Bangor and Brewer both have a story; asking for the top one must not
    # redraw the whole window, or the map looks like nothing changed.
    rows, _, spec = news_fetch.news_place_ranking(store, order="most", limit=1)
    assert len(rows) == 1
    coloured = [geoid for geoid, value in spec.layer.values.items() if value]
    assert len(coloured) == 1
    assert spec.legend.zero_label == "not in the top 1"
    assert spec.title.startswith("Top 1 towns")


def test_ask_no_story_map_makes_the_empty_places_stand_out(
    news_fetch: Any, store: NewsStore
) -> None:
    _, _, spec = news_fetch.news_place_ranking(store, order="none")
    assert spec.renderer.zero_style == "alert"
    assert spec.layer.values["2302945000"] == 0  # Machias, drawn as an absence


def test_network_links_name_their_stories(
    store: NewsStore, gazetteer: Gazetteer, municipalities: list[Municipality]
) -> None:
    # The interface counts the union of these, so a story two outlets ran
    # about two towns is one story everywhere; the indexes must be exact.
    _seed(store, gazetteer)
    result = query.network(store, municipalities=municipalities, county_names={})
    ids = result["story_ids"]
    assert len(ids) == len(set(ids))
    for link in result["links"] + result["county_links"]:
        assert len(link["groups"]) == link["stories"]
        assert all(0 <= i < len(ids) for i in link["groups"])
    syndicated = {
        ids[i]
        for link in result["links"]
        if link["target"] == "p:2301904000"
        for i in link["groups"]
    }
    assert len(syndicated) == 1  # both outlets' Bangor links point at the one story


def test_story_breakdown_puts_every_story_in_one_group(
    store: NewsStore, gazetteer: Gazetteer
) -> None:
    _seed(store, gazetteer)
    groups = {row["id"]: row["stories"] for row in query.story_breakdown(store)}
    # One story is about Bangor and Brewer; the Machias one was never tagged.
    assert groups["on_map"] == 1
    assert groups["untagged"] == 1
    assert sum(groups.values()) == store.counts()["groups"]
    # On the map means exactly what the map counts.
    assert groups["on_map"] == len(query.stories_in_view(store))


class _LeftoverTagger:
    """A tagger with a batch left by a failed run, and one more story waiting."""

    def __init__(self) -> None:
        self.prepared = False
        self.store = type("Store", (), {"spent_this_month": lambda self: 1.0})()

    def pending_batch(self) -> dict[str, Any] | None:
        return {"id": "leftover", "requests": {}}

    def wait_and_collect(self, on_poll: Any = None) -> dict[str, int]:
        return {"ok": 674}

    def prepare(self, limit: int | None = None) -> list[Any]:
        self.prepared = True
        return []


@pytest.mark.parametrize(("resume", "tags_the_rest"), [(False, True), (True, False)])
def test_a_leftover_batch_does_not_hold_up_the_new_stories(
    resume: bool, tags_the_rest: bool
) -> None:
    """Dec 23: a run that collected yesterday's batch left the day's 113 new
    stories untagged until the next run. Only --resume should stop there."""
    from main import _run_tagger

    tagger = _LeftoverTagger()
    _run_tagger(
        tagger,  # type: ignore[arg-type]
        noun="tagging",
        sample=None,
        estimate_only=False,
        yes=True,
        resume=resume,
    )
    assert tagger.prepared is tags_the_rest
