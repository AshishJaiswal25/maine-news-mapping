"""Shared fixtures.

The environment is set up *before* any ``src`` import, because
``src.utils.config`` builds its ``Settings`` singleton at import time. Patching
``os.environ`` from inside a fixture would be too late - the settings object
would already exist with production defaults.
"""

from __future__ import annotations

import os

# Must precede every src import in this file. A dummy key satisfies the
# require_anthropic_key() guard that graph construction performs; no test in
# this suite makes a real API call.
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-not-a-real-key")
os.environ.setdefault("MNEM_ENV", "test")
os.environ.setdefault("MNEM_LOG_LEVEL", "WARNING")
os.environ.setdefault("MNEM_RUN_COST_CEILING_USD", "1.00")
# Never let a test reach a real ArcGIS organisation, even if a .env is present.
os.environ["MNEM_ARCGIS_API_KEY"] = ""
os.environ["MNEM_ARCGIS_CLIENT_ID"] = ""
os.environ["MNEM_ARCGIS_CLIENT_SECRET"] = ""
os.environ["MNEM_ARCGIS_FEATURE_SERVICES"] = "{}"
os.environ["MNEM_MCP_SERVERS"] = "{}"
# Media Cloud is a live external archive with a two-per-minute limit. No
# test may reach it, even with a real key present in .env.
os.environ["MNEM_MEDIACLOUD_API_KEY"] = ""

from collections.abc import Iterator
from pathlib import Path

import pytest

from src.agent.repository import InMemoryRepository, JsonlRepository
from src.agent.schemas import DiscoveredOutlet, EnrichedOutlet, Evidence
from src.vocab import (
    AudienceMetric,
    CoverageType,
    Medium,
    OutletStatus,
    SourceType,
)


@pytest.fixture
def evidence() -> list[Evidence]:
    return [
        Evidence(
            url="https://example-maine-news.test/about",
            source_type=SourceType.OFFICIAL_SITE,
            title="About Us",
            excerpt="Serving Hancock County since 1851.",
        )
    ]


@pytest.fixture
def make_candidate(evidence: list[Evidence]):
    """Factory for ``DiscoveredOutlet`` instances."""

    def _make(
        name: str,
        url: str | None = None,
        *,
        medium: Medium = Medium.NEWSPAPER,
        confidence: float = 0.85,
        home_town: str | None = None,
    ) -> DiscoveredOutlet:
        return DiscoveredOutlet(
            name=name,
            website_url=url,
            likely_medium=medium,
            home_town=home_town,
            why_relevant="Weekly paper covering the town's selectboard and school board.",
            evidence=evidence,
            confidence=confidence,
        )

    return _make


@pytest.fixture
def make_enriched(evidence: list[Evidence]):
    """Factory for valid ``EnrichedOutlet`` instances."""

    def _make(name: str = "Test Weekly", **overrides) -> EnrichedOutlet:
        payload = {
            "name": name,
            "medium": Medium.NEWSPAPER,
            "status": OutletStatus.ACTIVE,
            "audience_estimate": 3200,
            "audience_metric": AudienceMetric.PRINT_CIRCULATION,
            "evidence": evidence,
            "confidence": 0.8,
        }
        payload.update(overrides)
        return EnrichedOutlet(**payload)

    return _make


@pytest.fixture
def memory_repo() -> InMemoryRepository:
    return InMemoryRepository()


@pytest.fixture
def jsonl_repo(tmp_path: Path) -> Iterator[JsonlRepository]:
    """A file-backed repository rooted in tmp_path, never the real data dir."""
    yield JsonlRepository(tmp_path / "state.jsonl")


@pytest.fixture
def coverage_claim():
    from src.agent.schemas import CoverageClaim

    def _make(town: str, kind: CoverageType = CoverageType.PRIMARY) -> CoverageClaim:
        return CoverageClaim(
            municipality_name=town,
            coverage_type=kind,
            confidence=0.9,
            reasoning="Files stories on this town's selectboard meetings.",
        )

    return _make
