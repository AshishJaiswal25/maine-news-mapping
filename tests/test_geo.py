"""Municipal geography tests.

Entirely offline. The TIGERweb attribute rows in ``ROWS`` are verbatim samples
from the live service, including the four genuinely ambiguous names and one of
each municipal form, so the classification and disambiguation logic is
exercised against the shapes Maine actually produces rather than invented ones.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.geo.gazetteer import Gazetteer, normalize
from src.geo.schemas import MunicipalGeometry, Municipality, classify
from src.geo.store import GeoNotIngestedError, GeoStore
from src.geo.tiger import _to_municipality
from src.vocab import MuniType


def _row(
    geoid: str,
    basename: str,
    name: str,
    county: str,
    cousubcc: str,
    lsadc: str,
) -> dict[str, Any]:
    return {
        "GEOID": geoid,
        "BASENAME": basename,
        "NAME": name,
        "COUNTY": county,
        "COUSUBCC": cousubcc,
        "LSADC": lsadc,
        "AREALAND": "123456",
        "AREAWATER": "789",
        "INTPTLAT": "+44.1234567",
        "INTPTLON": "-069.1234567",
    }


# One of each municipal form, plus every ambiguous name pair in Maine.
ROWS: list[dict[str, Any]] = [
    _row("2300508430", "Brunswick", "Brunswick town", "005", "T1", "43"),
    _row("2300100000", "Auburn", "Auburn city", "001", "C5", "25"),
    _row("2300761840", "Rangeley", "Rangeley town", "007", "T1", "43"),
    _row("2300761875", "Rangeley", "Rangeley plantation", "007", "T1", "39"),
    _row("2301939475", "Lincoln", "Lincoln town", "019", "T1", "43"),
    _row("2301739422", "Lincoln", "Lincoln plantation", "017", "T1", "39"),
    _row("2302778255", "Unity", "Unity town", "027", "T1", "43"),
    _row("2301178190", "Unity", "Unity UT", "011", "Z3", "46"),
    _row(
        "2301957936",
        "Penobscot Indian Island",
        "Penobscot Indian Island Reservation",
        "019",
        "Z2",
        "86",
    ),
    _row(
        "2300357936",
        "Penobscot Indian Island",
        "Penobscot Indian Island Reservation",
        "003",
        "Z2",
        "86",
    ),
    _row("2302100000", "Hibberts", "Hibberts gore", "021", "Z1", "31"),
    _row("2302900001", "Machias", "Machias town", "029", "T1", "43"),
    _row("2301500002", "St. George", "St. George town", "015", "T1", "43"),
    _row("2301900003", "Dover-Foxcroft", "Dover-Foxcroft town", "021", "T1", "43"),
    _row("2301100004", "China", "China town", "011", "T1", "43"),
]


@pytest.fixture
def municipalities() -> list[Municipality]:
    return [_to_municipality(row) for row in ROWS]


@pytest.fixture
def gazetteer(municipalities: list[Municipality]) -> Gazetteer:
    return Gazetteer(municipalities)


# --- classification ------------------------------------------------------


@pytest.mark.parametrize(
    ("lsadc", "cousubcc", "expected"),
    [
        ("43", "T1", MuniType.TOWN),
        ("25", "C5", MuniType.CITY),
        ("39", "T1", MuniType.PLANTATION),
        ("46", "Z3", MuniType.UNORGANIZED),
        ("86", "Z2", MuniType.RESERVATION),
        ("31", "Z1", MuniType.GORE),
        ("44", "T1", MuniType.TOWNSHIP),
    ],
)
def test_classify_maps_every_maine_form(lsadc: str, cousubcc: str, expected: MuniType) -> None:
    assert classify(lsadc, cousubcc) == expected


def test_classify_prefers_lsadc_over_cousubcc() -> None:
    """COUSUBCC collapses towns and plantations into T1; LSADC separates them.

    Reading only COUSUBCC would silently label all 29 Maine plantations as
    towns, which is the distinction the municipal analysis turns on.
    """
    assert classify("39", "T1") == MuniType.PLANTATION
    assert classify("43", "T1") == MuniType.TOWN


def test_classify_falls_back_for_unknown_lsadc() -> None:
    assert classify("99", "Z3") == MuniType.UNORGANIZED


def test_classify_unknown_codes_are_other_not_an_error() -> None:
    """A new TIGER vintage must degrade one row, not abort 529."""
    assert classify("99", "XX") == MuniType.OTHER


# --- attribute conversion ------------------------------------------------


def test_to_municipality_parses_a_tiger_row() -> None:
    municipality = _to_municipality(ROWS[0])
    assert municipality.geoid == "2300508430"
    assert municipality.name == "Brunswick"
    assert municipality.full_name == "Brunswick town"
    assert municipality.muni_type is MuniType.TOWN
    assert municipality.county_fips == "005"
    assert municipality.county_geoid == "23005"
    assert municipality.land_area_m2 == 123456


def test_area_fields_tolerate_null() -> None:
    """TIGERweb returns the area fields as strings and occasionally as null."""
    row = {**ROWS[0], "AREALAND": None, "AREAWATER": ""}
    municipality = _to_municipality(row)
    assert municipality.land_area_m2 == 0
    assert municipality.water_area_m2 == 0


def test_unorganized_territory_has_no_town_government(municipalities: list[Municipality]) -> None:
    """The distinction is substantive: no selectboard means no municipal channel."""
    by_geoid = {m.geoid: m for m in municipalities}
    assert by_geoid["2301178190"].has_town_government is False  # Unity UT
    assert by_geoid["2302100000"].has_town_government is False  # Hibberts gore
    assert by_geoid["2300508430"].has_town_government is True  # Brunswick town


def test_geoid_must_be_ten_digits() -> None:
    with pytest.raises(ValueError, match="10 digits"):
        Municipality(
            geoid="2300584X30",
            name="X",
            full_name="X",
            muni_type=MuniType.TOWN,
            county_fips="005",
            latitude=44.0,
            longitude=-69.0,
        )


# --- normalization -------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Brunswick", "brunswick"),
        ("Brunswick town", "brunswick"),
        ("BRUNSWICK TOWN", "brunswick"),
        ("Town of Brunswick", "brunswick"),
        ("  Brunswick  ", "brunswick"),
        ("St. George", "st george"),
        ("Saint George", "st george"),
        ("St George", "st george"),
        ("Dover-Foxcroft", "dover foxcroft"),
        ("Unity UT", "unity"),
        ("Rangeley plantation", "rangeley"),
        ("Hibberts gore", "hibberts"),
    ],
)
def test_normalize(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


def test_normalize_does_not_mangle_names_beginning_with_st() -> None:
    """ "Stacyville" must not be treated as a "Saint" abbreviation."""
    assert normalize("Stacyville") == "stacyville"
    assert normalize("Stockton Springs") == "stockton springs"


# --- resolution ----------------------------------------------------------


def test_resolve_exact(gazetteer: Gazetteer) -> None:
    match = gazetteer.resolve("Machias")
    assert match.outcome == "exact"
    assert match.geoid == "2302900001"
    assert match.resolved_name == "Machias town"


def test_resolve_normalized(gazetteer: Gazetteer) -> None:
    match = gazetteer.resolve("town of machias")
    assert match.outcome == "normalized"
    assert match.geoid == "2302900001"


def test_resolve_saint_variants_agree(gazetteer: Gazetteer) -> None:
    for spelling in ("St. George", "Saint George", "ST GEORGE"):
        assert gazetteer.resolve(spelling).geoid == "2301500002"


def test_resolve_miss_is_a_result_not_an_exception(gazetteer: Gazetteer) -> None:
    match = gazetteer.resolve("Portsmouth")
    assert match.outcome == "not_found"
    assert match.resolved is False
    assert match.note is not None


def test_resolve_empty_name(gazetteer: Gazetteer) -> None:
    assert gazetteer.resolve("   ").outcome == "not_found"


def test_ambiguous_name_refuses_to_guess(gazetteer: Gazetteer) -> None:
    """Rangeley town and Rangeley plantation are both in Franklin County.

    A county qualifier cannot separate them, so an unqualified "Rangeley" must
    come back ambiguous rather than picking one.
    """
    match = gazetteer.resolve("Rangeley")
    assert match.outcome == "ambiguous"
    assert match.resolved is False
    assert set(match.candidates) == {"2300761840", "2300761875"}
    assert "Rangeley" in (match.note or "")


def test_ambiguous_name_resolves_with_a_form_qualifier(gazetteer: Gazetteer) -> None:
    assert gazetteer.resolve("Rangeley plantation").geoid == "2300761875"
    assert gazetteer.resolve("Rangeley town").geoid == "2300761840"


def test_ambiguous_name_resolves_with_a_muni_type_hint(gazetteer: Gazetteer) -> None:
    match = gazetteer.resolve("Rangeley", muni_type=MuniType.PLANTATION)
    assert match.geoid == "2300761875"


def test_ambiguous_name_resolves_with_a_county_hint(gazetteer: Gazetteer) -> None:
    """Lincoln town is in Penobscot; Lincoln plantation is in Oxford."""
    assert gazetteer.resolve("Lincoln", county_fips="019").geoid == "2301939475"
    assert gazetteer.resolve("Lincoln", county_fips="017").geoid == "2301739422"


def test_embedded_county_qualifier(gazetteer: Gazetteer) -> None:
    for form in ("Lincoln, Penobscot County", "Lincoln, Penobscot", "Lincoln (Penobscot)"):
        assert gazetteer.resolve(form).geoid == "2301939475", form


def test_state_qualifier_is_ignored(gazetteer: Gazetteer) -> None:
    assert gazetteer.resolve("Machias, ME").geoid == "2302900001"
    assert gazetteer.resolve("Machias, Maine").geoid == "2302900001"


def test_same_full_name_in_two_counties_stays_ambiguous(gazetteer: Gazetteer) -> None:
    """The two Penobscot Indian Island Reservations share even their full name.

    Nothing but a county qualifier can separate them, so the bare name must not
    silently resolve to whichever was ingested first.
    """
    match = gazetteer.resolve("Penobscot Indian Island Reservation")
    assert match.outcome == "ambiguous"
    assert len(match.candidates) == 2
    assert gazetteer.resolve("Penobscot Indian Island", county_fips="019").geoid == "2301957936"


def test_ambiguous_keys_are_derived_from_the_boundary_set(gazetteer: Gazetteer) -> None:
    assert gazetteer.ambiguous_keys == frozenset(
        {"rangeley", "lincoln", "unity", "penobscot indian island"}
    )


def test_resolve_many_preserves_order(gazetteer: Gazetteer) -> None:
    matches = gazetteer.resolve_many(["Machias", "Nowhere", "Brunswick"])
    assert [m.query for m in matches] == ["Machias", "Nowhere", "Brunswick"]
    assert [m.outcome for m in matches] == ["exact", "not_found", "exact"]


def test_nonlocal_homonyms_are_flagged_but_still_resolve(gazetteer: Gazetteer) -> None:
    """China, Maine resolves fine. The flag is for counting mentions in prose."""
    assert gazetteer.resolve("China").geoid == "2301100004"
    assert gazetteer.is_nonlocal_homonym("China") is True
    assert gazetteer.is_nonlocal_homonym("Machias") is False


def test_gazetteer_len_counts_subdivisions(gazetteer: Gazetteer) -> None:
    assert len(gazetteer) == len(ROWS)


# --- store ---------------------------------------------------------------


def test_store_round_trip(tmp_path: Path, municipalities: list[Municipality]) -> None:
    store = GeoStore(tmp_path)
    geometries = [
        MunicipalGeometry(
            geoid=m.geoid,
            geometry={
                "type": "Polygon",
                "coordinates": [[[-69.0, 44.0], [-69.0, 44.1], [-68.9, 44.0], [-69.0, 44.0]]],
            },
        )
        for m in municipalities
    ]

    assert store.is_ingested() is False
    manifest = store.write(
        municipalities, geometries, vintage="current", simplify_offset=0.001, source="test"
    )
    assert store.is_ingested() is True
    assert manifest.municipality_count == len(municipalities)

    reloaded = store.read_municipalities()
    assert reloaded == sorted(municipalities, key=lambda m: m.geoid)

    boundaries = store.read_boundaries()
    assert boundaries["type"] == "FeatureCollection"
    assert len(boundaries["features"]) == len(geometries)
    assert store.read_manifest().source == "test"


def test_store_writes_sorted_output_for_diffability(
    tmp_path: Path, municipalities: list[Municipality]
) -> None:
    """Stable ordering means a re-fetch produces a byte-comparable file."""
    store = GeoStore(tmp_path)
    store.write(
        list(reversed(municipalities)), [], vintage="current", simplify_offset=0.0, source="t"
    )
    first = store.municipalities_path.read_text(encoding="utf-8")

    store.write(municipalities, [], vintage="current", simplify_offset=0.0, source="t")
    assert store.municipalities_path.read_text(encoding="utf-8") == first

    geoids = [row["geoid"] for row in json.loads(first)]
    assert geoids == sorted(geoids)


def test_reading_before_ingestion_says_what_to_run(tmp_path: Path) -> None:
    store = GeoStore(tmp_path)
    with pytest.raises(GeoNotIngestedError, match=r"main\.py geo fetch"):
        store.read_municipalities()
    with pytest.raises(GeoNotIngestedError):
        store.read_manifest()
    with pytest.raises(GeoNotIngestedError):
        store.read_boundaries()


def test_geometry_rejects_non_polygon() -> None:
    with pytest.raises(ValueError, match="Polygon"):
        MunicipalGeometry(geoid="2300508430", geometry={"type": "Point", "coordinates": [0, 0]})
