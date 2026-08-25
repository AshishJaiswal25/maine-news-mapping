"""Read model over collected data.

``QueryStore`` is the read-side counterpart to ``agent.repository.Repository``.
It is separate because the two have different shapes: the write side deals in
runs and staged candidates, the read side deals in an approved registry and in
what has actually been surveyed.

Survey coverage is derived from collection-run records rather than tracked
separately. A run whose scope was "Washington County, Maine" that completed on
a given date *is* the evidence that the county was surveyed then. Deriving it
means the two can never drift apart.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from src.agent.repository import JsonlRepository
from src.agent.schemas import CoverageClaim, EnrichedOutlet
from src.utils.logger import get_logger
from src.vocab import CandidateStatus, CoverageType, Medium, OutletStatus, OwnershipType

log = get_logger(__name__)


@dataclass(frozen=True)
class RegistryEntry:
    """One approved outlet, flattened for querying."""

    dedupe_key: str
    name: str
    medium: Medium
    status: OutletStatus
    website_url: str | None
    ownership_name: str | None
    ownership_type: OwnershipType
    funding_models: tuple[str, ...]
    primary_topics: tuple[str, ...]
    coverage: tuple[CoverageClaim, ...]
    reviewer: str | None
    enriched: bool
    confidence: float

    def covers(self, municipality: str, *, kinds: Sequence[CoverageType] | None = None) -> bool:
        """Whether this outlet claims coverage of ``municipality``.

        Name comparison is case- and whitespace-insensitive. It is *not* fuzzy:
        a near-miss here would silently attribute coverage to the wrong town,
        which is worse than reporting nothing.
        """
        target = municipality.strip().casefold()
        allowed = set(kinds) if kinds else None
        return any(
            claim.municipality_name.strip().casefold() == target
            and (allowed is None or claim.coverage_type in allowed)
            for claim in self.coverage
        )

    @property
    def owner_key(self) -> str:
        """Normalized owner identity for concentration analysis."""
        if not self.ownership_name:
            return f"unknown:{self.dedupe_key}"
        return self.ownership_name.strip().casefold()


@dataclass(frozen=True)
class SurveyRecord:
    """One completed collection sweep - evidence that a scope was surveyed."""

    scope: str
    surveyed_at: datetime
    candidates_found: int
    status: str


@dataclass
class SurveyCoverage:
    """What has and has not been looked at.

    Consumed by every answer. ``scopes`` is deliberately free text, matching
    what was actually passed to the collection agent, because pretending it is
    a clean list of counties would overstate what we know.
    """

    surveys: list[SurveyRecord] = field(default_factory=list)
    outlets_in_registry: int = 0
    pending_review: int = 0

    @property
    def scopes(self) -> list[str]:
        return sorted({record.scope for record in self.surveys if record.scope})

    @property
    def last_surveyed_at(self) -> datetime | None:
        if not self.surveys:
            return None
        return max(record.surveyed_at for record in self.surveys)

    @property
    def is_empty(self) -> bool:
        """True when nothing has been surveyed and no answer can be grounded."""
        return not self.surveys or self.outlets_in_registry == 0


@runtime_checkable
class QueryStore(Protocol):
    """Read-only access to collected data."""

    def registry(self) -> list[RegistryEntry]:
        """Every human-approved outlet."""
        ...

    def survey_coverage(self) -> SurveyCoverage:
        """What has been surveyed, and when."""
        ...

    def known_municipalities(self) -> list[str]:
        """Municipality names appearing in any coverage claim.

        Note what this is *not*: the list of all Maine municipalities. Until
        boundary data is loaded there is no way to enumerate towns that no
        outlet mentions, which is precisely the set a news-desert query needs.
        Tools that depend on the full list must say so rather than return a
        misleadingly short answer.
        """
        ...

    def has_municipal_boundaries(self) -> bool:
        """Whether the full municipality list is available.

        Gates any question of the form "which towns have no ...".
        """
        ...


class JsonlQueryStore:
    """Read model over the JSONL collection store.

    Reads the same file the collection agent appends to, so a query issued
    immediately after a review reflects that decision.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._repository = JsonlRepository(path) if path else JsonlRepository()

    def _approved(self) -> list[tuple[str, EnrichedOutlet | None, object]]:
        # Reaches into the repository's candidate map directly: same package
        # boundary, and the read side needs the staged records rather than the
        # protocol's public run/candidate accessors.
        staged = self._repository._candidates.values()
        return [
            (item.dedupe_key, item.enriched, item)
            for item in staged
            if item.status == CandidateStatus.PROMOTED
        ]

    def registry(self) -> list[RegistryEntry]:
        entries: list[RegistryEntry] = []
        for dedupe_key, enriched, staged in self._approved():
            candidate = staged.candidate  # type: ignore[attr-defined]
            if enriched is not None:
                entries.append(
                    RegistryEntry(
                        dedupe_key=dedupe_key,
                        name=enriched.name,
                        medium=enriched.medium,
                        status=enriched.status,
                        website_url=enriched.website_url or candidate.website_url,
                        ownership_name=enriched.ownership_name,
                        ownership_type=enriched.ownership_type,
                        funding_models=tuple(m.value for m in enriched.funding_models),
                        primary_topics=tuple(enriched.primary_topics),
                        coverage=tuple(enriched.coverage),
                        reviewer=staged.reviewer,  # type: ignore[attr-defined]
                        enriched=True,
                        confidence=enriched.confidence,
                    )
                )
            else:
                # Approved but never enriched. Kept, and flagged, because
                # dropping it would understate the registry while including it
                # silently would imply fields we never established.
                entries.append(
                    RegistryEntry(
                        dedupe_key=dedupe_key,
                        name=candidate.name,
                        medium=candidate.likely_medium,
                        status=OutletStatus.UNKNOWN,
                        website_url=candidate.website_url,
                        ownership_name=None,
                        ownership_type=OwnershipType.UNKNOWN,
                        funding_models=(),
                        primary_topics=(),
                        coverage=(),
                        reviewer=staged.reviewer,  # type: ignore[attr-defined]
                        enriched=False,
                        confidence=candidate.confidence,
                    )
                )
        return entries

    def survey_coverage(self) -> SurveyCoverage:
        surveys = [
            SurveyRecord(
                scope=str(record.parameters.get("scope", "")),
                surveyed_at=record.finished_at or record.started_at,
                candidates_found=record.candidates_found,
                status=record.status.value,
            )
            for record in self._repository.recent_runs(limit=500)
            # A run that aborted on budget surveyed its scope only partially;
            # counting it as complete coverage would overstate what we looked at.
            if record.status.value in ("succeeded", "awaiting_review")
        ]
        return SurveyCoverage(
            surveys=surveys,
            outlets_in_registry=len(self.registry()),
            pending_review=len(self._repository.pending_candidates(limit=1000)),
        )

    def known_municipalities(self) -> list[str]:
        names = {
            claim.municipality_name.strip()
            for entry in self.registry()
            for claim in entry.coverage
            if claim.municipality_name.strip()
        }
        return sorted(names)

    def has_municipal_boundaries(self) -> bool:
        # Becomes a real check once TIGER boundaries are loaded, either into
        # PostGIS or as a published ArcGIS Enterprise feature layer.
        return False
