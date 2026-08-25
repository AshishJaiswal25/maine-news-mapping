"""PostGIS schema for the Maine News Ecosystem Map.

Layout
------
Geography      county, municipality, block_group, legislative_district
Crosswalks     muni_block_group, muni_legislative_district
Demographics   municipality_demographics                       (Layer C seed)
Layer A        outlet, outlet_coverage, outlet_social_account
Collection     collection_run, outlet_candidate, provenance

Two conventions run through the whole schema and are load-bearing:

1. **Municipality is the join key.** Every layer resolves to a 10-digit Census
   county-subdivision GEOID. Source data is loaded at native resolution and
   apportioned to municipalities through the crosswalk tables, never by a
   lossy centroid-in-polygon guess.

2. **Nothing the agent asserts is trusted silently.** Any field an LLM
   produced has a matching ``provenance`` row carrying its source URL,
   confidence, and the model that produced it. This is a research dataset that
   funders and municipalities are meant to act on, so every claim has to be
   traceable back to evidence.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import TYPE_CHECKING

from geoalchemy2 import Geometry
from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from src.db.enums import (
    AudienceMetric,
    CandidateStatus,
    CoverageType,
    Frequency,
    Medium,
    MuniType,
    OutletClass,
    OutletStatus,
    OwnershipType,
    RunStatus,
    RunType,
    SourceType,
    sa_enum,
)

if TYPE_CHECKING:
    pass

# WGS84. Chosen as the storage CRS because everything downstream - ArcGIS
# feature services, GeoJSON, web maps - expects it. Area and distance work is
# done by transforming to EPSG:26919 (UTM 19N, Maine's zone) at query time.
SRID = 4326

# ---------------------------------------------------------------------------
# Geography
# ---------------------------------------------------------------------------


class County(Base, TimestampMixin):
    """Maine's 16 counties. Coarse reporting unit and rollup target."""

    __tablename__ = "county"

    geoid: Mapped[str] = mapped_column(String(5), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    tiger_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    geom: Mapped[object] = mapped_column(
        Geometry("MULTIPOLYGON", srid=SRID, spatial_index=True), nullable=False
    )

    municipalities: Mapped[list[Municipality]] = relationship(back_populates="county")

    def __repr__(self) -> str:
        return f"<County {self.geoid} {self.name}>"


class Municipality(Base, TimestampMixin):
    """A Maine county subdivision - the project's primary unit of analysis.

    ``geoid`` is the 10-digit Census code (2 state + 3 county + 5 subdivision).
    Includes unorganized territories, which have no town government and are
    where coverage gaps are most severe.
    """

    __tablename__ = "municipality"

    geoid: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    county_geoid: Mapped[str] = mapped_column(
        String(5), ForeignKey("county.geoid", ondelete="RESTRICT"), nullable=False
    )
    muni_type: Mapped[MuniType] = mapped_column(
        sa_enum(MuniType, "muni_type"), nullable=False, default=MuniType.OTHER
    )
    # TIGER CLASSFP, retained so muni_type can be re-derived if we revise the
    # mapping without re-downloading the shapefiles.
    classfp: Mapped[str | None] = mapped_column(String(2))
    land_area_sqm: Mapped[int | None] = mapped_column(Numeric(20, 0))
    water_area_sqm: Mapped[int | None] = mapped_column(Numeric(20, 0))
    tiger_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    geom: Mapped[object] = mapped_column(
        Geometry("MULTIPOLYGON", srid=SRID, spatial_index=True), nullable=False
    )
    # Stored rather than computed per query: the web map requests point markers
    # for ~490 municipalities on every pan.
    centroid: Mapped[object | None] = mapped_column(
        Geometry("POINT", srid=SRID, spatial_index=True)
    )

    county: Mapped[County] = relationship(back_populates="municipalities")
    demographics: Mapped[MunicipalityDemographics | None] = relationship(
        back_populates="municipality", uselist=False, cascade="all, delete-orphan"
    )
    coverage: Mapped[list[OutletCoverage]] = relationship(back_populates="municipality")

    __table_args__ = (
        Index("ix_municipality_county_geoid", "county_geoid"),
        Index("ix_municipality_name", "name"),
        CheckConstraint("char_length(geoid) = 10", name="geoid_len"),
    )

    def __repr__(self) -> str:
        return f"<Municipality {self.geoid} {self.name}>"


class BlockGroup(Base, TimestampMixin):
    """Census block groups - the resolution most ACS and FCC data arrives at."""

    __tablename__ = "block_group"

    geoid: Mapped[str] = mapped_column(String(12), primary_key=True)
    county_geoid: Mapped[str] = mapped_column(
        String(5), ForeignKey("county.geoid", ondelete="RESTRICT"), nullable=False
    )
    population: Mapped[int | None] = mapped_column(Integer)
    tiger_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    geom: Mapped[object] = mapped_column(
        Geometry("MULTIPOLYGON", srid=SRID, spatial_index=True), nullable=False
    )

    __table_args__ = (Index("ix_block_group_county_geoid", "county_geoid"),)


class LegislativeDistrict(Base, TimestampMixin):
    """State House and Senate districts.

    The brief raises legislative districts as a possible unit of analysis. They
    are kept as an overlay reachable through a crosswalk rather than as the
    primary key, since they are redrawn every decade while towns are stable.
    """

    __tablename__ = "legislative_district"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    chamber: Mapped[str] = mapped_column(String(6), nullable=False)
    district_number: Mapped[str] = mapped_column(String(10), nullable=False)
    tiger_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    geom: Mapped[object] = mapped_column(
        Geometry("MULTIPOLYGON", srid=SRID, spatial_index=True), nullable=False
    )

    __table_args__ = (
        CheckConstraint("chamber IN ('house', 'senate')", name="chamber_valid"),
        UniqueConstraint("chamber", "district_number", "tiger_year", name="chamber_district_year"),
    )


# ---------------------------------------------------------------------------
# Crosswalks
# ---------------------------------------------------------------------------


class MuniBlockGroup(Base):
    """Area- and population-weighted municipality/block-group overlap.

    ``pop_fraction`` is what apportions ACS estimates. It is derived from block
    populations inside the intersection where available, and falls back to
    ``area_fraction``. The two diverge sharply in Maine, where a block group
    can span a populated village and a large empty township - which is exactly
    the case that a naive area-weighted join gets wrong.
    """

    __tablename__ = "muni_block_group"

    municipality_geoid: Mapped[str] = mapped_column(
        String(10), ForeignKey("municipality.geoid", ondelete="CASCADE"), primary_key=True
    )
    block_group_geoid: Mapped[str] = mapped_column(
        String(12), ForeignKey("block_group.geoid", ondelete="CASCADE"), primary_key=True
    )
    area_fraction: Mapped[float] = mapped_column(Float, nullable=False)
    pop_fraction: Mapped[float] = mapped_column(Float, nullable=False)
    pop_fraction_is_estimated: Mapped[bool] = mapped_column(nullable=False, default=False)

    __table_args__ = (
        CheckConstraint("area_fraction >= 0 AND area_fraction <= 1", name="area_frac_range"),
        CheckConstraint("pop_fraction >= 0 AND pop_fraction <= 1", name="pop_frac_range"),
        Index("ix_muni_block_group_block_group_geoid", "block_group_geoid"),
    )


class MuniLegislativeDistrict(Base):
    """Municipality/legislative-district overlap, for district-level rollups."""

    __tablename__ = "muni_legislative_district"

    municipality_geoid: Mapped[str] = mapped_column(
        String(10), ForeignKey("municipality.geoid", ondelete="CASCADE"), primary_key=True
    )
    district_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("legislative_district.id", ondelete="CASCADE"), primary_key=True
    )
    area_fraction: Mapped[float] = mapped_column(Float, nullable=False)
    pop_fraction: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (Index("ix_muni_legislative_district_district_id", "district_id"),)


# ---------------------------------------------------------------------------
# Demographics (Layer C seed)
# ---------------------------------------------------------------------------


class MunicipalityDemographics(Base, TimestampMixin):
    """ACS 5-year estimates apportioned to municipalities.

    Only the fields Layer A needs to be interpretable are here: you cannot say
    whether a town is underserved without knowing how many people live there
    and whether they can get online. The rest of Layer C lands later.
    """

    __tablename__ = "municipality_demographics"

    municipality_geoid: Mapped[str] = mapped_column(
        String(10), ForeignKey("municipality.geoid", ondelete="CASCADE"), primary_key=True
    )
    acs_year: Mapped[int] = mapped_column(SmallInteger, primary_key=True)

    population: Mapped[int | None] = mapped_column(Integer)
    median_age: Mapped[float | None] = mapped_column(Float)
    # The brief notes older communities lean on print and radio, so the 65+
    # share drives which media a town actually depends on.
    population_65_plus: Mapped[int | None] = mapped_column(Integer)
    median_household_income: Mapped[int | None] = mapped_column(Integer)
    households_total: Mapped[int | None] = mapped_column(Integer)
    households_with_broadband: Mapped[int | None] = mapped_column(Integer)
    households_no_internet: Mapped[int | None] = mapped_column(Integer)
    # Layer C linguistic diversity. Populated by a later ACS pull.
    language_other_than_english: Mapped[int | None] = mapped_column(Integer)

    # True when values were apportioned from block groups rather than published
    # directly for this subdivision. Apportioned figures carry more error and
    # should not be quoted to three significant figures.
    is_apportioned: Mapped[bool] = mapped_column(nullable=False, default=False)

    municipality: Mapped[Municipality] = relationship(back_populates="demographics")

    @property
    def broadband_share(self) -> float | None:
        """Fraction of households with a broadband subscription."""
        if not self.households_total or self.households_with_broadband is None:
            return None
        return self.households_with_broadband / self.households_total

    @property
    def share_65_plus(self) -> float | None:
        if not self.population or self.population_65_plus is None:
            return None
        return self.population_65_plus / self.population


# ---------------------------------------------------------------------------
# Layer A: local producers of news
# ---------------------------------------------------------------------------


class Outlet(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Anything that produces or publishes news or civic information in Maine.

    Deliberately broad, matching the brief: a town manager's email list and a
    Facebook parents group are producers here, alongside the Bangor Daily News.
    Excluding them would hide the informal channels that many Maine towns
    actually rely on.
    """

    __tablename__ = "outlet"

    name: Mapped[str] = mapped_column(String(300), nullable=False)
    # Stable human-readable key, used for idempotent seed loads and as the
    # dedupe target for agent discovery.
    slug: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)

    medium: Mapped[Medium] = mapped_column(sa_enum(Medium, "medium"), nullable=False)
    outlet_class: Mapped[OutletClass] = mapped_column(
        sa_enum(OutletClass, "outlet_class"), nullable=False, default=OutletClass.UNKNOWN
    )
    frequency: Mapped[Frequency] = mapped_column(
        sa_enum(Frequency, "frequency"), nullable=False, default=Frequency.UNKNOWN
    )
    status: Mapped[OutletStatus] = mapped_column(
        sa_enum(OutletStatus, "outlet_status"), nullable=False, default=OutletStatus.UNKNOWN
    )

    # Where the newsroom sits. Distinct from what it covers - a Portland
    # newsroom covering Aroostook County is the pattern the map is built to
    # expose, so home base and coverage are never conflated.
    home_municipality_geoid: Mapped[str | None] = mapped_column(
        String(10), ForeignKey("municipality.geoid", ondelete="SET NULL")
    )
    street_address: Mapped[str | None] = mapped_column(String(300))
    city: Mapped[str | None] = mapped_column(String(120))
    postal_code: Mapped[str | None] = mapped_column(String(10))
    # Geocoded via the Enterprise MCP find_address_candidates tool.
    location: Mapped[object | None] = mapped_column(
        Geometry("POINT", srid=SRID, spatial_index=True)
    )

    website_url: Mapped[str | None] = mapped_column(String(500))
    rss_url: Mapped[str | None] = mapped_column(String(500))

    ownership_name: Mapped[str | None] = mapped_column(String(300))
    ownership_type: Mapped[OwnershipType] = mapped_column(
        sa_enum(OwnershipType, "ownership_type"), nullable=False, default=OwnershipType.UNKNOWN
    )
    # Normalized owner key so the concentration map groups correctly despite
    # "Gannett", "Gannett Co., Inc." and "GANNETT" appearing in sources.
    ownership_key: Mapped[str | None] = mapped_column(String(200))

    staff_total: Mapped[int | None] = mapped_column(SmallInteger)
    staff_editorial: Mapped[int | None] = mapped_column(SmallInteger)

    audience_estimate: Mapped[int | None] = mapped_column(Integer)
    audience_metric: Mapped[AudienceMetric] = mapped_column(
        sa_enum(AudienceMetric, "audience_metric"),
        nullable=False,
        default=AudienceMetric.UNKNOWN,
    )
    audience_as_of: Mapped[dt.date | None] = mapped_column(Date)

    funding_models: Mapped[list[str]] = mapped_column(
        ARRAY(String(48)), nullable=False, server_default="{}"
    )
    primary_topics: Mapped[list[str]] = mapped_column(
        ARRAY(String(80)), nullable=False, server_default="{}"
    )
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(String(8)), nullable=False, server_default="{}"
    )

    year_founded: Mapped[int | None] = mapped_column(SmallInteger)
    year_closed: Mapped[int | None] = mapped_column(SmallInteger)

    # Free-text analyst notes. Not agent-writable.
    notes: Mapped[str | None] = mapped_column(Text)
    # Whether a human has signed off on this row.
    is_verified: Mapped[bool] = mapped_column(nullable=False, default=False)

    coverage: Mapped[list[OutletCoverage]] = relationship(
        back_populates="outlet", cascade="all, delete-orphan"
    )
    social_accounts: Mapped[list[OutletSocialAccount]] = relationship(
        back_populates="outlet", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_outlet_medium", "medium"),
        Index("ix_outlet_status", "status"),
        Index("ix_outlet_ownership_key", "ownership_key"),
        Index("ix_outlet_home_municipality_geoid", "home_municipality_geoid"),
        CheckConstraint(
            "year_closed IS NULL OR year_founded IS NULL OR year_closed >= year_founded",
            name="closed_after_founded",
        ),
        CheckConstraint(
            "staff_total IS NULL OR staff_editorial IS NULL OR staff_editorial <= staff_total",
            name="editorial_within_total",
        ),
        # A closed outlet must say when it closed; that date is the whole point
        # of tracking closures.
        CheckConstraint(
            "status <> 'closed' OR year_closed IS NOT NULL",
            name="closed_needs_year",
        ),
    )

    def __repr__(self) -> str:
        return f"<Outlet {self.slug} ({self.medium})>"


class OutletCoverage(Base, TimestampMixin):
    """Which municipalities an outlet actually covers, and how seriously.

    Many-to-many rather than a single service-area polygon because real
    coverage is ragged: a weekly may cover four towns closely and mention six
    others, and drawing that as one polygon would overstate its reach.
    """

    __tablename__ = "outlet_coverage"

    outlet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("outlet.id", ondelete="CASCADE"), primary_key=True
    )
    municipality_geoid: Mapped[str] = mapped_column(
        String(10), ForeignKey("municipality.geoid", ondelete="CASCADE"), primary_key=True
    )
    coverage_type: Mapped[CoverageType] = mapped_column(
        sa_enum(CoverageType, "coverage_type"), nullable=False
    )
    # 0-1. Below settings.min_auto_promote_confidence this row is advisory only
    # and excluded from the published news-desert layer.
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)

    outlet: Mapped[Outlet] = relationship(back_populates="coverage")
    municipality: Mapped[Municipality] = relationship(back_populates="coverage")

    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        Index("ix_outlet_coverage_municipality_geoid", "municipality_geoid"),
        Index("ix_outlet_coverage_coverage_type", "coverage_type"),
    )


class OutletSocialAccount(Base, TimestampMixin):
    """Social handles per outlet.

    Separate table because one outlet has many, and because Layer D will track
    follower counts over time from these rows.
    """

    __tablename__ = "outlet_social_account"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    outlet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("outlet.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(40), nullable=False)
    handle: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str | None] = mapped_column(String(500))
    follower_count: Mapped[int | None] = mapped_column(Integer)
    as_of: Mapped[dt.date | None] = mapped_column(Date)

    outlet: Mapped[Outlet] = relationship(back_populates="social_accounts")

    __table_args__ = (
        UniqueConstraint("outlet_id", "platform", "handle", name="outlet_platform_handle"),
        Index("ix_outlet_social_account_outlet_id", "outlet_id"),
    )


# ---------------------------------------------------------------------------
# Collection: runs, staged candidates, provenance
# ---------------------------------------------------------------------------


class CollectionRun(Base, UUIDPrimaryKeyMixin):
    """One execution of an agent pipeline, with its cost.

    Tracked because agent runs cost money and produce data of varying quality.
    Being able to say "these 40 outlets came from run X, which used model Y on
    date Z" is what makes the dataset auditable.
    """

    __tablename__ = "collection_run"

    run_type: Mapped[RunType] = mapped_column(sa_enum(RunType, "run_type"), nullable=False)
    status: Mapped[RunStatus] = mapped_column(
        sa_enum(RunStatus, "run_status"), nullable=False, default=RunStatus.RUNNING
    )
    # LangGraph thread id, so a run can be resumed after a review interrupt.
    thread_id: Mapped[str | None] = mapped_column(String(64), index=True)

    model: Mapped[str] = mapped_column(String(80), nullable=False)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, default=0)

    # Scope the run was given, e.g. {"county_geoid": "23019"}.
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    candidates_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)

    candidates: Mapped[list[OutletCandidate]] = relationship(back_populates="run")

    __table_args__ = (Index("ix_collection_run_started_at", "started_at"),)

    def __repr__(self) -> str:
        return f"<CollectionRun {self.id} {self.run_type} {self.status}>"


class OutletCandidate(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """An outlet the agent found, staged for human review before promotion.

    The agent never writes ``outlet`` rows directly. Discovery is the step most
    prone to plausible-sounding errors - defunct papers, aggregators
    misidentified as newsrooms, one outlet under two names - and a wrong row in
    the registry propagates into every map built on top of it.
    """

    __tablename__ = "outlet_candidate"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("collection_run.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[CandidateStatus] = mapped_column(
        sa_enum(CandidateStatus, "candidate_status"),
        nullable=False,
        default=CandidateStatus.PENDING,
    )

    name: Mapped[str] = mapped_column(String(300), nullable=False)
    website_url: Mapped[str | None] = mapped_column(String(500))
    proposed_medium: Mapped[Medium | None] = mapped_column(sa_enum(Medium, "medium"))
    proposed_municipality_geoid: Mapped[str | None] = mapped_column(String(10))

    # Full agent-proposed field set, kept verbatim so a rejected candidate can
    # be re-examined without re-running the agent.
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    # Normalized key (domain, or slugified name) used to detect duplicates
    # against both `outlet` and earlier candidates.
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    evidence_urls: Mapped[list[str]] = mapped_column(
        ARRAY(String(500)), nullable=False, server_default="{}"
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    agent_rationale: Mapped[str | None] = mapped_column(Text)

    # Set when promoted, so the candidate and the row it became stay linked.
    promoted_outlet_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("outlet.id", ondelete="SET NULL")
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(120))
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)

    run: Mapped[CollectionRun] = relationship(back_populates="candidates")

    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        # A decided candidate must record who decided it.
        CheckConstraint(
            "status = 'pending' OR status = 'needs_info' OR reviewed_by IS NOT NULL",
            name="decided_needs_reviewer",
        ),
        Index("ix_outlet_candidate_status", "status"),
        Index("ix_outlet_candidate_dedupe_key", "dedupe_key"),
        Index("ix_outlet_candidate_run_id", "run_id"),
    )

    def __repr__(self) -> str:
        return f"<OutletCandidate {self.name!r} {self.status}>"


class Provenance(Base, UUIDPrimaryKeyMixin):
    """Where one field value on one row came from.

    Generic (entity_type, entity_id, field_name) rather than per-table
    provenance columns: the alternative triples the width of every table and
    still cannot record two competing sources for the same field, which happens
    constantly with ownership and circulation figures.
    """

    __tablename__ = "provenance"

    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    field_name: Mapped[str] = mapped_column(String(80), nullable=False)
    # Stringified value as asserted by this source. Kept so a later
    # contradiction is visible instead of silently overwritten.
    value: Mapped[str | None] = mapped_column(Text)

    source_type: Mapped[SourceType] = mapped_column(
        sa_enum(SourceType, "source_type"), nullable=False
    )
    source_url: Mapped[str | None] = mapped_column(String(500))
    source_title: Mapped[str | None] = mapped_column(String(300))
    retrieved_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    # Null for deterministic ETL; set for anything an LLM asserted.
    model: Mapped[str | None] = mapped_column(String(80))
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("collection_run.id", ondelete="SET NULL")
    )
    # Verbatim snippet supporting the claim. The single most useful field when
    # a newsroom disputes what the map says about them.
    excerpt: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        # Anything an LLM asserted must name the model that asserted it.
        CheckConstraint(
            "source_type <> 'agent_inference' OR model IS NOT NULL",
            name="inference_needs_model",
        ),
        Index("ix_provenance_entity", "entity_type", "entity_id"),
        Index("ix_provenance_entity_field", "entity_type", "entity_id", "field_name"),
        Index("ix_provenance_run_id", "run_id"),
    )

    def __repr__(self) -> str:
        return f"<Provenance {self.entity_type}.{self.field_name} from {self.source_type}>"
