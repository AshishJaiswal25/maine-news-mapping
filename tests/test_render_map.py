"""The render_map contract.

These tests pin the guarantee that separates this schema from a plain
rendering instruction: a map spec can always say why it is not drawing
something. A choropleth built from partial survey data, presented without that
distinction, reads as "these towns have no news" when the truth is "these towns
have not been looked at". Every rejection below exists to make that
unrepresentable rather than merely discouraged.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.query.schemas import (
    Answer,
    MapLayer,
    MapRenderer,
    MapSpec,
    SurveyNote,
)


def _survey_note() -> SurveyNote:
    return SurveyNote(completeness="partial", caveat="Two counties surveyed.")


def _values() -> dict[str, float]:
    return {"2302941960": 0.82, "2300508430": 0.10}


# --- the "no map" path ---------------------------------------------------


def test_none_requires_a_reason() -> None:
    spec = MapSpec.none("No rows to display.")
    assert spec.status == "unavailable"
    assert spec.kind == "none"
    assert spec.reason == "No rows to display."


def test_unavailable_without_a_reason_is_rejected() -> None:
    """A blank map area with no explanation is the failure mode being prevented."""
    with pytest.raises(ValidationError, match="must say why"):
        MapSpec(status="unavailable", kind="none")


def test_bare_construction_is_rejected() -> None:
    """``MapSpec()`` would default to unavailable with no reason."""
    with pytest.raises(ValidationError, match="must say why"):
        MapSpec()


def test_answer_supplies_an_explained_default() -> None:
    """The Answer default must not trip the validator.

    Regression: making ``reason`` mandatory broke ``default_factory=MapSpec``,
    and no test constructed an Answer without an explicit spec, so it passed.
    """
    answer = Answer(text="...", survey_note=_survey_note())
    assert answer.map_spec.status == "unavailable"
    assert answer.map_spec.reason


# --- ready specs need something to draw ----------------------------------


def test_choropleth_ready_without_a_layer_is_rejected() -> None:
    """An empty map reads as "no data anywhere", which is a false finding."""
    with pytest.raises(ValidationError, match="needs a layer"):
        MapSpec(status="ready", kind="choropleth")


def test_choropleth_ready_without_a_renderer_is_rejected() -> None:
    with pytest.raises(ValidationError, match="needs a renderer"):
        MapSpec(
            status="ready",
            kind="choropleth",
            layer=MapLayer(mode="value_join", values=_values()),
        )


def test_value_join_needs_values() -> None:
    with pytest.raises(ValidationError, match="needs a non-empty values map"):
        MapSpec(
            status="ready",
            kind="choropleth",
            layer=MapLayer(mode="value_join"),
            renderer=MapRenderer(type="class_breaks", field="desert_score"),
        )


def test_feature_service_needs_a_url() -> None:
    with pytest.raises(ValidationError, match="needs feature_service_url"):
        MapSpec(
            status="ready",
            kind="choropleth",
            layer=MapLayer(mode="feature_service"),
            renderer=MapRenderer(type="class_breaks", field="desert_score"),
        )


def test_inline_geojson_needs_geojson() -> None:
    with pytest.raises(ValidationError, match="needs geojson"):
        MapSpec(
            status="ready",
            kind="points",
            layer=MapLayer(mode="inline_geojson"),
            renderer=MapRenderer(type="simple"),
        )


def test_non_geographic_kinds_need_no_layer() -> None:
    """A table or bar chart is rendered from rows, not geometry."""
    spec = MapSpec(status="ready", kind="bar", label_field="town", value_field="outlets")
    assert spec.layer is None


# --- the two named query types ------------------------------------------


def test_desert_map_spec() -> None:
    """ "Show me the desert map": a choropleth over towns, class breaks."""
    spec = MapSpec(
        status="ready",
        kind="choropleth",
        title="Maine news deserts by town",
        layer=MapLayer(mode="value_join", join_key="geoid", values=_values()),
        renderer=MapRenderer(type="class_breaks", field="desert_score", breaks=[0.25, 0.5, 0.75]),
    )
    assert spec.layer is not None
    assert spec.layer.mode == "value_join"
    assert spec.renderer is not None
    assert spec.renderer.type == "class_breaks"
    assert spec.legend.show is True


def test_distribution_map_spec() -> None:
    """ "Show the distribution of outlets": the same pipeline, points instead."""
    spec = MapSpec(
        status="ready",
        kind="points",
        title="Outlet distribution",
        layer=MapLayer(
            mode="inline_geojson",
            geojson={"type": "FeatureCollection", "features": []},
        ),
        renderer=MapRenderer(type="heatmap"),
    )
    assert spec.kind == "points"
    assert spec.renderer is not None
    assert spec.renderer.type == "heatmap"


def test_the_two_named_types_differ_only_in_kind_and_renderer() -> None:
    """The brief's claim that these are one pipeline with a field swapped."""
    shared = {
        "status": "ready",
        "layer": MapLayer(mode="value_join", values=_values()),
    }
    desert = MapSpec(
        **shared, kind="choropleth", renderer=MapRenderer(type="class_breaks", field="desert_score")
    )
    distribution = MapSpec(
        **shared,
        kind="points",
        renderer=MapRenderer(type="graduated_symbol", field="outlet_count"),
    )
    assert desert.layer == distribution.layer
    assert desert.basemap == distribution.basemap


# --- renderer -----------------------------------------------------------


def test_breaks_must_ascend() -> None:
    """Descending breaks silently invert a choropleth's meaning."""
    with pytest.raises(ValidationError, match="must ascend"):
        MapRenderer(type="class_breaks", field="desert_score", breaks=[0.75, 0.25])


def test_breaks_may_be_empty_for_the_frontend_to_choose() -> None:
    assert MapRenderer(type="class_breaks", field="x").breaks == []


def test_unknown_renderer_type_is_rejected() -> None:
    """New symbolizations extend the enum; they do not become a parallel tool."""
    with pytest.raises(ValidationError):
        MapRenderer(type="hexbin")  # type: ignore[arg-type]


# --- wire format ---------------------------------------------------------


def test_round_trips_through_json() -> None:
    spec = MapSpec(
        status="ready",
        kind="choropleth",
        title="Maine news deserts by town",
        layer=MapLayer(mode="value_join", values=_values()),
        renderer=MapRenderer(type="class_breaks", field="desert_score", breaks=[0.5]),
    )
    assert MapSpec.model_validate_json(spec.model_dump_json()) == spec


def test_extra_fields_are_rejected() -> None:
    """The frontend switches on known fields; an ignored typo renders nothing."""
    with pytest.raises(ValidationError):
        MapSpec(status="ready", kind="choropleth", rendererType="class_breaks")


def test_join_key_defaults_to_geoid() -> None:
    """GEOID is the project's join key everywhere."""
    assert MapLayer(mode="value_join", values=_values()).join_key == "geoid"


def test_a_regions_map_needs_its_places_not_values() -> None:
    regions = MapRenderer(type="regions")
    with pytest.raises(ValidationError, match="needs the places in each region"):
        MapSpec(
            status="ready", kind="choropleth", layer=MapLayer(mode="value_join"), renderer=regions
        )
    spec = MapSpec(
        status="ready",
        kind="choropleth",
        layer=MapLayer(mode="value_join", county_categories={"23019": "r1"}),
        renderer=regions,
    )
    assert spec.layer.values == {}
