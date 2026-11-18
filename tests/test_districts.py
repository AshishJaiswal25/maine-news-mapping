"""Legislative districts: the block crosswalk and the lookups built on it. No network."""

from __future__ import annotations

from typing import Any

from src.geo.districts import (
    Block,
    build_crosswalk,
    check,
    district_id,
    district_name,
    districts_by_town,
    towns_by_district,
)


def box(x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
    }


# Town A straddles the line between the two districts; B lies wholly in D2, has
# land but nobody living there; C is water, with no land block at all.
TOWNS = {"A": box(0, 0, 2, 1), "B": box(2, 0, 3, 1), "C": box(5, 5, 5.1, 5.1)}
DISTRICTS = {"H001": box(0, 0, 1, 1), "H002": box(1, 0, 6, 6)}
BLOCKS = [
    Block(0.5, 0.5, population=30, land_m2=10),  # A, in H001
    Block(1.5, 0.5, population=10, land_m2=10),  # A, in H002
    Block(1.6, 0.6, population=0, land_m2=10),  # A, in H002, empty
    Block(2.5, 0.5, population=0, land_m2=100),  # B: land, no residents
    Block(9.0, 9.0, population=4, land_m2=1),  # outside every town and district
]


def test_a_split_town_is_divided_by_its_residents_and_an_empty_one_by_land() -> None:
    rows, unplaced = build_crosswalk(BLOCKS, TOWNS, DISTRICTS, {"C": (5.05, 5.05)})
    by_id = {row["id"]: row for row in rows}

    assert by_id["H001"]["towns"] == [{"geoid": "A", "population": 30, "share": 0.75}]
    assert by_id["H001"]["population"] == 30
    assert by_id["H002"]["towns"] == [
        {"geoid": "A", "population": 10, "share": 0.25},
        {"geoid": "B", "population": 0, "share": 1.0},
        # No land block falls in the water town, so its own point places it.
        {"geoid": "C", "population": 0, "share": 1.0},
    ]
    assert unplaced == {"blocks": 1, "population": 4}


def test_a_district_holding_only_empty_land_of_a_populated_town_does_not_get_it() -> None:
    towns = {"A": box(0, 0, 2, 1)}
    blocks = [Block(0.5, 0.5, population=30, land_m2=10), Block(1.5, 0.5, 0, 10)]
    rows, _ = build_crosswalk(blocks, towns, DISTRICTS)
    by_id = {row["id"]: row for row in rows}
    # Nobody in A lives in H002, so a story about A is not a story about H002.
    assert by_id["H002"]["towns"] == []
    senate = [{"id": "S001", "towns": [{"geoid": "A"}]}]
    assert check({"chambers": {"house": rows, "senate": senate}}, ["A"]) == [
        "house: 1 districts hold no town (H002)"
    ]


def test_lookups_work_both_ways_and_ids_never_look_like_a_county() -> None:
    assert district_id("house", 7) == "H007" and district_id("senate", 30) == "S030"
    assert district_name("senate", 30) == "Senate District 30"
    payload = {
        "chambers": {
            "house": [
                {"id": "H001", "towns": [{"geoid": "A", "share": 0.75}]},
                {"id": "H002", "towns": [{"geoid": "A", "share": 0.25}, {"geoid": "B"}]},
            ],
            "senate": [{"id": "S001", "towns": [{"geoid": "A"}, {"geoid": "B"}]}],
        }
    }
    assert districts_by_town(payload)["house"] == {"A": ["H001", "H002"], "B": ["H002"]}
    assert districts_by_town(payload)["senate"] == {"A": ["S001"], "B": ["S001"]}
    assert [t["geoid"] for t in towns_by_district(payload)["H002"]] == ["A", "B"]
    assert districts_by_town(None) == {"house": {}, "senate": {}}
    assert check(payload, ["A", "B", "Z"]) == [
        "house: 1 towns are in no district (Z)",
        "senate: 1 towns are in no district (Z)",
    ]
