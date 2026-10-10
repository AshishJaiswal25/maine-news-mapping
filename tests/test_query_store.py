"""The read model, and the ArcGIS-backed implementation of it.

Two clusters here. The first pins fixes to bugs that let the read side make
false claims: a news-desert query that was structurally inverted, and a filter
that was accepted and silently dropped. The second covers reading outlets from
feature layers we do not own, where the schema is configuration rather than an
assumption.

No test makes a network call. The ArcGIS layer is a stubbed row source.
"""

from __future__ import annotations

from typing import Any

import pytest

from src.query import fetches
from src.query.store import (
    ArcGISQueryStore,
    JsonlQueryStore,
    RegistryEntry,
    build_query_store,
)
from src.vocab import CoverageType, Medium, OutletStatus, OwnershipType


class TestFullMunicipalityList:
    """The set a news-desert query iterates must be every town, not every
    mentioned town. Iterating mentions returns covered towns as deserts and
    omits every genuinely uncovered one, which is inverted rather than partial.
    """

    def test_known_municipalities_is_the_whole_state(self) -> None:
        store = JsonlQueryStore()
        if not store.has_municipal_boundaries():
            pytest.skip("boundary set not ingested in this environment")

        names = store.known_municipalities()
        assert len(names) > 400, "should be the full subdivision list, not mentioned towns only"
        assert "Machias" in names, "a town no outlet mentions must still be present"

    def test_boundaries_flag_follows_the_ingested_set(self) -> None:
        # Previously hardcoded False, which left news_deserts permanently
        # unanswerable even with all 529 subdivisions sitting on disk.
        from src.geo.store import GeoStore

        assert JsonlQueryStore().has_municipal_boundaries() is GeoStore().is_ingested()


class TestNewsDesertFilter:
    def test_unapplied_population_filter_is_reported_not_ignored(self) -> None:
        """Silently dropping the filter would return every small town while
        presenting the list as though it had been filtered."""
        store = JsonlQueryStore()
        if not store.has_municipal_boundaries():
            pytest.skip("boundary set not ingested in this environment")

        _, note = fetches.news_deserts(store, min_population=5000)
        assert note is not None
        assert "NOT applied" in note
        assert "5000" in note

    def test_no_note_about_population_when_none_was_asked_for(self) -> None:
        store = JsonlQueryStore()
        if not store.has_municipal_boundaries():
            pytest.skip("boundary set not ingested in this environment")

        _, note = fetches.news_deserts(store)
        assert note is None or "NOT applied" not in note


@pytest.fixture
def arcgis_store(monkeypatch: pytest.MonkeyPatch):
    """Build an ArcGIS store over canned rows using a caller-supplied schema."""

    def _build(
        outlets: list[dict[str, Any]],
        coverage: list[dict[str, Any]] | None = None,
        field_map: dict[str, str] | None = None,
        layers: dict[str, str] | None = None,
    ) -> ArcGISQueryStore:
        configured = layers if layers is not None else {"outlets": "https://x.test/FS/0"}
        if coverage:
            configured = {**configured, "coverage": "https://x.test/FS/1"}
        monkeypatch.setattr("src.utils.config.settings.arcgis_feature_services", configured)

        def fake_fetch_all_rows(key: str, **_: Any) -> list[dict[str, Any]]:
            return outlets if key == "outlets" else (coverage or [])

        monkeypatch.setattr("src.query.store.arcgis_online.fetch_all_rows", fake_fetch_all_rows)
        return ArcGISQueryStore(field_map=field_map or {})

    return _build


class TestArcGISQueryStore:
    def test_reads_outlets_through_a_configured_field_map(self, arcgis_store) -> None:
        """The layer's column names are configuration, not an assumption. This
        is what lets us point at a layer whose schema we have never seen."""
        store = arcgis_store(
            outlets=[
                {
                    "OBJECTID": 7,
                    "OUTLET_NAME": "The Quoddy Tides",
                    "MEDIA_TYPE": "newspaper",
                    "OPERATING": "active",
                }
            ],
            field_map={
                "id": "OBJECTID",
                "name": "OUTLET_NAME",
                "medium": "MEDIA_TYPE",
                "status": "OPERATING",
            },
        )

        entries = store.registry()
        assert len(entries) == 1
        assert entries[0].name == "The Quoddy Tides"
        assert entries[0].medium is Medium.NEWSPAPER
        assert entries[0].status is OutletStatus.ACTIVE

    def test_unmapped_vocabulary_values_degrade_rather_than_raise(self, arcgis_store) -> None:
        """A layer we do not own will not use our exact strings. One odd row
        must not make the entire registry unreadable."""
        store = arcgis_store(
            outlets=[{"OBJECTID": 1, "name": "Odd One", "medium": "carrier pigeon"}],
        )
        entry = store.registry()[0]
        assert entry.medium is Medium.OTHER
        assert entry.ownership_type is OwnershipType.UNKNOWN

    def test_joins_coverage_rows_onto_outlets(self, arcgis_store) -> None:
        store = arcgis_store(
            outlets=[{"OBJECTID": 7, "name": "The Quoddy Tides"}],
            coverage=[
                {"OBJECTID": 7, "municipality_name": "Eastport", "coverage_type": "primary"},
                {"OBJECTID": 7, "municipality_name": "Lubec", "coverage_type": "secondary"},
            ],
        )
        entry = store.registry()[0]
        assert len(entry.coverage) == 2
        assert entry.covers("Eastport", kinds=[CoverageType.PRIMARY])
        assert not entry.covers("Lubec", kinds=[CoverageType.PRIMARY])

    def test_outlets_without_a_coverage_layer_have_no_claims(self, arcgis_store) -> None:
        """A layer of outlet locations with no outlet-to-town relationships
        supports "where are the newsrooms" but not "who covers this town"."""
        store = arcgis_store(outlets=[{"OBJECTID": 1, "name": "Somewhere Weekly"}])
        assert store.registry()[0].coverage == ()

    def test_missing_outlet_layer_returns_empty_rather_than_raising(self, arcgis_store) -> None:
        store = arcgis_store(outlets=[], layers={"broadband": "https://x.test/FS/9"})
        assert store.registry() == []

    def test_rows_are_attributed_to_the_layer_not_to_our_review(self, arcgis_store) -> None:
        """These were never staged through our human review step, and the
        provenance must not imply otherwise."""
        store = arcgis_store(outlets=[{"OBJECTID": 1, "name": "Somewhere Weekly"}])
        assert store.registry()[0].reviewer == "source feature layer"


class TestArcGISSurveyCoverage:
    def test_undeclared_scope_reports_nothing_surveyed(
        self, arcgis_store, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A layer holding rows for one county does not mean that county was
        surveyed. Inferring a scope would let a gap in someone else's data be
        reported as a finding about Maine."""
        monkeypatch.setattr("src.utils.config.settings.arcgis_coverage_scope", "")
        store = arcgis_store(outlets=[{"OBJECTID": 1, "name": "Somewhere Weekly"}])

        coverage = store.survey_coverage()
        assert coverage.scopes == []
        assert coverage.outlets_in_registry == 1

    def test_declared_scope_is_reported_verbatim(
        self, arcgis_store, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "src.utils.config.settings.arcgis_coverage_scope", "Washington and Hancock counties"
        )
        store = arcgis_store(outlets=[{"OBJECTID": 1, "name": "Somewhere Weekly"}])
        assert store.survey_coverage().scopes == ["Washington and Hancock counties"]


class TestStoreSelection:
    def test_defaults_to_the_local_collection_store(self) -> None:
        assert isinstance(build_query_store(), JsonlQueryStore)

    def test_read_source_switches_the_implementation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """One place decides where answers come from, so the API, the CLI, and
        any future MCP server cannot disagree about it."""
        monkeypatch.setattr("src.utils.config.settings.read_source", "arcgis")
        assert isinstance(build_query_store(), ArcGISQueryStore)


class TestProtocolConformance:
    def test_both_stores_satisfy_the_same_protocol(self) -> None:
        """The fetches, the query agent, and the API are identical either way.
        Only the row source differs."""
        for store in (JsonlQueryStore(), ArcGISQueryStore()):
            for method in (
                "registry",
                "survey_coverage",
                "known_municipalities",
                "has_municipal_boundaries",
            ):
                assert callable(getattr(store, method))

    def test_registry_entry_shape_is_identical_from_either_source(self, arcgis_store) -> None:
        store = arcgis_store(outlets=[{"OBJECTID": 1, "name": "Somewhere Weekly"}])
        assert isinstance(store.registry()[0], RegistryEntry)


class TestEscapeDecoding:
    """The model intermittently emits escape sequences as literal characters
    inside its JSON string, which then render as a visible "\\n" or "\\u2014".
    Observed in a real answer, so it cannot be left to chance."""

    def test_literal_newlines_become_real_ones(self) -> None:
        from src.query.agent import _decode_stray_escapes

        assert _decode_stray_escapes("one.\\n\\nTwo.") == "one.\n\nTwo."

    def test_literal_unicode_escapes_become_characters(self) -> None:
        from src.query.agent import _decode_stray_escapes

        assert _decode_stray_escapes("registry \\u2014 nobody") == "registry — nobody"

    def test_latex_dashes_become_dashes(self) -> None:
        from src.query.agent import _decode_stray_escapes

        # "\\ndash" in the model's JSON arrives here as a newline plus "dash".
        assert _decode_stray_escapes("Media Cloud\ndash indexed") == "Media Cloud\u2013indexed"
        assert _decode_stray_escapes("Aroostook County \ndash Blaine") == (
            "Aroostook County \u2014 Blaine"
        )
        assert _decode_stray_escapes("week \\mdash busy") == "week \u2014 busy"

    def test_ordinary_text_is_untouched(self) -> None:
        from src.query.agent import _decode_stray_escapes

        text = "The Quoddy Tides covers Eastport — 47 stories."
        assert _decode_stray_escapes(text) == text

    def test_model_answer_cleans_on_validation(self) -> None:
        from src.query.agent import _ModelAnswer

        answer = _ModelAnswer(text="a.\\n\\nb \\u2014 c", unanswerable_reason="x \\u2014 y")
        assert answer.text == "a.\n\nb — c"
        assert answer.unanswerable_reason == "x — y"


def test_pasted_credentials_lose_surrounding_whitespace_and_quotes() -> None:
    from src.utils.config import Settings

    settings = Settings(ANTHROPIC_API_KEY=' "sk-ant-test" \n', mediacloud_api_key="mc-key ")
    assert settings.anthropic_api_key == "sk-ant-test"
    assert settings.mediacloud_api_key == "mc-key"
