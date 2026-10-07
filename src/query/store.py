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
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from src.agent.repository import JsonlRepository
from src.agent.schemas import CoverageClaim, EnrichedOutlet
from src.geo.store import GeoStore
from src.tools import arcgis_online
from src.utils.config import settings
from src.utils.logger import get_logger
from src.vocab import CandidateStatus, CoverageType, Medium, OutletStatus, OwnershipType

log = get_logger(__name__)


def _all_municipality_names() -> list[str]:
    """Every Maine subdivision name from the ingested boundary set.

    Read from disk each call rather than cached at import: the boundary set can
    be re-fetched between requests, and 529 rows is a millisecond.
    """
    store = GeoStore()
    if not store.is_ingested():
        return []
    return sorted(m.name for m in store.read_municipalities())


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
        """Every Maine municipality, when the boundary set is ingested.

        This must be the full list of roughly 529 subdivisions, not the towns
        some outlet happens to mention. A news-desert query iterates this set
        looking for absences, so returning only mentioned towns would report
        covered towns as deserts and omit every genuinely uncovered one - an
        answer that is not merely incomplete but inverted.

        Callers must check :meth:`has_municipal_boundaries` first.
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
        return _all_municipality_names()

    def has_municipal_boundaries(self) -> bool:
        return GeoStore().is_ingested()


# --- ArcGIS-backed read model ------------------------------------------------

# Our field names, mapped onto whatever the layer calls them. Defaults are
# guesses at conventional names and are expected to be overridden; nothing here
# assumes a schema we have not seen.
DEFAULT_FIELD_MAP: dict[str, str] = {
    "id": "OBJECTID",
    "name": "name",
    "medium": "medium",
    "status": "status",
    "website_url": "website_url",
    "ownership_name": "ownership_name",
    "ownership_type": "ownership_type",
    "municipality_name": "municipality_name",
    "municipality_geoid": "municipality_geoid",
    "coverage_type": "coverage_type",
}

# Layer keys this store expects in MNEM_ARCGIS_FEATURE_SERVICES.
OUTLET_LAYER = "outlets"
COVERAGE_LAYER = "coverage"


def _coerce[EnumT: StrEnum](value: Any, enum_cls: type[EnumT], default: EnumT) -> EnumT:
    """Map a layer value onto one of our vocabularies, or fall back.

    Layers we do not own will not use our exact vocabulary strings. An
    unrecognized value degrades to the vocabulary's "unknown" member and is
    logged, rather than raising - one odd row must not make the whole registry
    unreadable.
    """
    if value is None:
        return default
    text = str(value).strip().casefold().replace(" ", "_").replace("-", "_")
    for member in enum_cls:
        if member.value == text:
            return member
    log.debug("arcgis.unmapped_value", enum=enum_cls.__name__, value=value)
    return default


class ArcGISQueryStore:
    """Read model over ArcGIS feature layers maintained outside this project.

    The same four-method protocol as :class:`JsonlQueryStore`, so the fetches,
    the query agent, and the API are identical either way. What differs is only
    where rows come from.

    Two things this store cannot know, and does not pretend to:

    * **Review status.** Rows in someone else's layer were not staged and
      approved through our human review step. They are reported as reviewed by
      the layer, not by us, so the provenance stays honest.
    * **Survey coverage.** There are no collection runs behind this data, so
      what the layer claims to cover has to be declared in
      ``MNEM_ARCGIS_COVERAGE_SCOPE``. Left unset, every answer reports coverage
      as unknown rather than inferring a scope from which rows happen to exist.
    """

    def __init__(
        self,
        field_map: dict[str, str] | None = None,
        *,
        outlet_layer: str = OUTLET_LAYER,
        coverage_layer: str | None = COVERAGE_LAYER,
    ) -> None:
        self.fields = {**DEFAULT_FIELD_MAP, **(field_map or settings.arcgis_field_map)}
        self.outlet_layer = outlet_layer
        self.coverage_layer = coverage_layer

    def _field(self, key: str) -> str:
        return self.fields.get(key, key)

    def _value(self, row: dict[str, Any], key: str) -> Any:
        return row.get(self._field(key))

    def _coverage_by_outlet(self) -> dict[str, list[CoverageClaim]]:
        """Coverage claims grouped by outlet id.

        Returns empty when no coverage layer is configured. That is a real
        state, not an error: a layer of outlet locations with no outlet-to-town
        relationships supports "where are the newsrooms" but not "who covers
        this town", and the fetches already report the difference.
        """
        if not self.coverage_layer or self.coverage_layer not in settings.arcgis_feature_services:
            return {}

        claims: dict[str, list[CoverageClaim]] = {}
        for row in arcgis_online.fetch_all_rows(self.coverage_layer):
            outlet_id = str(self._value(row, "id") or "")
            town = self._value(row, "municipality_name")
            if not outlet_id or not town:
                continue
            claims.setdefault(outlet_id, []).append(
                CoverageClaim(
                    municipality_name=str(town),
                    municipality_geoid=(
                        str(self._value(row, "municipality_geoid"))
                        if self._value(row, "municipality_geoid")
                        else None
                    ),
                    coverage_type=_coerce(
                        self._value(row, "coverage_type"), CoverageType, CoverageType.SECONDARY
                    ),
                    confidence=1.0,
                    reasoning="Recorded in the source feature layer.",
                )
            )
        return claims

    def registry(self) -> list[RegistryEntry]:
        if self.outlet_layer not in settings.arcgis_feature_services:
            log.warning("arcgis.no_outlet_layer", expected=self.outlet_layer)
            return []

        coverage = self._coverage_by_outlet()
        entries: list[RegistryEntry] = []

        for row in arcgis_online.fetch_all_rows(self.outlet_layer):
            name = self._value(row, "name")
            if not name:
                continue
            outlet_id = str(self._value(row, "id") or name)
            entries.append(
                RegistryEntry(
                    dedupe_key=outlet_id,
                    name=str(name),
                    medium=_coerce(self._value(row, "medium"), Medium, Medium.OTHER),
                    status=_coerce(self._value(row, "status"), OutletStatus, OutletStatus.UNKNOWN),
                    website_url=(
                        str(self._value(row, "website_url"))
                        if self._value(row, "website_url")
                        else None
                    ),
                    ownership_name=(
                        str(self._value(row, "ownership_name"))
                        if self._value(row, "ownership_name")
                        else None
                    ),
                    ownership_type=_coerce(
                        self._value(row, "ownership_type"), OwnershipType, OwnershipType.UNKNOWN
                    ),
                    funding_models=(),
                    primary_topics=(),
                    coverage=tuple(coverage.get(outlet_id, ())),
                    reviewer="source feature layer",
                    enriched=True,
                    confidence=1.0,
                )
            )

        log.info("arcgis.registry_loaded", outlets=len(entries), with_coverage=len(coverage))
        return entries

    def survey_coverage(self) -> SurveyCoverage:
        entries = self.registry()
        scope = settings.arcgis_coverage_scope.strip()

        surveys: list[SurveyRecord] = []
        if scope:
            # One synthetic record standing for the declared scope. Dated now
            # because a layer read has no meaningful "surveyed at" of its own;
            # if the layer publishes an edit date, prefer that.
            surveys.append(
                SurveyRecord(
                    scope=scope,
                    surveyed_at=datetime.now(UTC),
                    candidates_found=len(entries),
                    status="succeeded",
                )
            )

        return SurveyCoverage(
            surveys=surveys,
            outlets_in_registry=len(entries),
            pending_review=0,
        )

    def known_municipalities(self) -> list[str]:
        return _all_municipality_names()

    def has_municipal_boundaries(self) -> bool:
        return GeoStore().is_ingested()


def build_query_store() -> QueryStore:
    """The store the read side should use, per ``MNEM_READ_SOURCE``.

    One place decides, so the API, the CLI, and any future MCP server cannot
    disagree about where answers come from.
    """
    if settings.read_source == "arcgis":
        return ArcGISQueryStore()
    return JsonlQueryStore()
