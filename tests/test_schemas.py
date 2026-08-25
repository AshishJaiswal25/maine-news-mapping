"""Structured-output contracts.

These tests are the guard against the failure mode that matters most for this
project: an LLM returning a confident record that is internally contradictory
or unsourced. Every rejection below is a class of bad data that would otherwise
reach the map.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.agent.schemas import (
    DiscoveredOutlet,
    EnrichedOutlet,
    Evidence,
    normalize_host,
    slugify,
)
from src.vocab import AudienceMetric, Medium, OutletStatus, SourceType


class TestEvidence:
    def test_requires_absolute_http_url(self) -> None:
        with pytest.raises(ValidationError, match="absolute http"):
            Evidence(url="example.com/about", source_type=SourceType.OFFICIAL_SITE)

    def test_rejects_non_http_scheme(self) -> None:
        with pytest.raises(ValidationError, match="absolute http"):
            Evidence(url="ftp://example.com/x", source_type=SourceType.OFFICIAL_SITE)

    def test_stamps_retrieval_time(self, evidence: list[Evidence]) -> None:
        assert evidence[0].retrieved_at.tzinfo is not None


class TestDiscoveredOutlet:
    def test_evidence_is_mandatory(self) -> None:
        """A candidate with no source is a guess, not a finding."""
        with pytest.raises(ValidationError):
            DiscoveredOutlet(
                name="Phantom Gazette",
                likely_medium=Medium.NEWSPAPER,
                why_relevant="Seems plausible.",
                confidence=0.9,
                evidence=[],
            )

    def test_dedupe_key_uses_registrable_domain(self, make_candidate) -> None:
        candidate = make_candidate("The Ellsworth American", "https://www.ellsworthamerican.com/x")
        assert candidate.dedupe_key == "ellsworthamerican.com"

    def test_dedupe_key_falls_back_to_slug_for_platform_hosts(self, make_candidate) -> None:
        """A Facebook group's host identifies the platform, not the outlet."""
        candidate = make_candidate("Cape POD", "https://www.facebook.com/groups/capepod")
        assert candidate.dedupe_key == "cape-pod"

    def test_dedupe_key_stable_without_url(self, make_candidate) -> None:
        assert make_candidate("Machias Town Office").dedupe_key == "machias-town-office"


class TestEnrichedOutlet:
    def test_closed_requires_a_year(self, evidence: list[Evidence]) -> None:
        """A documented closure is only useful with its date."""
        with pytest.raises(ValidationError, match="year_closed"):
            EnrichedOutlet(
                name="Defunct Weekly",
                medium=Medium.NEWSPAPER,
                status=OutletStatus.CLOSED,
                evidence=evidence,
                confidence=0.7,
            )

    def test_audience_number_requires_a_unit(self, evidence: list[Evidence]) -> None:
        """5,000 subscribers and 5,000 followers are not the same measurement."""
        with pytest.raises(ValidationError, match="audience_metric"):
            EnrichedOutlet(
                name="Ambiguous Weekly",
                medium=Medium.NEWSPAPER,
                audience_estimate=5000,
                audience_metric=AudienceMetric.UNKNOWN,
                evidence=evidence,
                confidence=0.7,
            )

    def test_editorial_staff_cannot_exceed_total(self, evidence: list[Evidence]) -> None:
        with pytest.raises(ValidationError, match="staff_editorial"):
            EnrichedOutlet(
                name="Impossible Weekly",
                medium=Medium.NEWSPAPER,
                staff_total=3,
                staff_editorial=11,
                evidence=evidence,
                confidence=0.7,
            )

    def test_closure_cannot_precede_founding(self, evidence: list[Evidence]) -> None:
        with pytest.raises(ValidationError, match="year_closed precedes"):
            EnrichedOutlet(
                name="Time Traveller",
                medium=Medium.NEWSPAPER,
                status=OutletStatus.CLOSED,
                year_founded=1990,
                year_closed=1985,
                evidence=evidence,
                confidence=0.7,
            )

    def test_unknowns_are_permitted(self, evidence: list[Evidence]) -> None:
        """Unknown must be cheaper than guessing, or the model will guess."""
        outlet = EnrichedOutlet(
            name="Thinly Documented Newsletter",
            medium=Medium.NEWSLETTER,
            evidence=evidence,
            confidence=0.35,
            unresolved=["ownership: no About page", "staffing: not stated anywhere"],
        )
        assert outlet.status is OutletStatus.UNKNOWN
        assert outlet.staff_total is None
        assert len(outlet.unresolved) == 2

    def test_valid_record_round_trips(self, make_enriched, coverage_claim) -> None:
        outlet = make_enriched(coverage=[coverage_claim("Ellsworth")])
        restored = EnrichedOutlet.model_validate(outlet.model_dump(mode="json"))
        assert restored.coverage[0].municipality_name == "Ellsworth"
        assert restored.audience_estimate == 3200

    def test_extra_fields_rejected(self, evidence: list[Evidence]) -> None:
        """Blocks the model inventing fields we would then silently drop."""
        with pytest.raises(ValidationError):
            EnrichedOutlet(
                name="Creative Weekly",
                medium=Medium.NEWSPAPER,
                evidence=evidence,
                confidence=0.5,
                estimated_vibe="upbeat",
            )


class TestHelpers:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("https://www.example.com/path", "example.com"),
            ("http://EXAMPLE.com", "example.com"),
            ("example.com", "example.com"),
            (None, None),
            ("", None),
        ],
    )
    def test_normalize_host(self, raw: str | None, expected: str | None) -> None:
        assert normalize_host(raw) == expected

    def test_slugify_collapses_punctuation(self) -> None:
        assert slugify("  The Ellsworth American, Inc. ") == "the-ellsworth-american-inc"
