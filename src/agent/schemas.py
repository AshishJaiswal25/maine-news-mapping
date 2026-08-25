"""Domain objects exchanged between graph nodes and returned by the LLM.

These are the structured-output contracts. Two rules shape them:

* **Every claim carries evidence.** A discovered or enriched outlet without a
  source URL is not a finding, it is a guess. The models make evidence a
  required field so the LLM cannot omit it and still validate.

* **Unknown is a legal answer.** Each vocabulary has an ``unknown`` member and
  numeric fields are optional. Forcing a choice on thin evidence is how a
  research dataset silently fills up with confident fiction.
"""

from __future__ import annotations

import datetime as dt
import re
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.vocab import (
    AudienceMetric,
    CoverageType,
    Frequency,
    FundingModel,
    Medium,
    OutletClass,
    OutletStatus,
    OwnershipType,
    SourceType,
)

_SLUG_STRIP = re.compile(r"[^a-z0-9]+")
# Hosts that indicate a platform page rather than an outlet's own site. A
# Facebook page can legitimately *be* the outlet, but it is never usable as the
# dedupe key, because dozens of unrelated outlets share the host.
PLATFORM_HOSTS = frozenset(
    {
        "facebook.com",
        "m.facebook.com",
        "instagram.com",
        "twitter.com",
        "x.com",
        "tiktok.com",
        "youtube.com",
        "nextdoor.com",
        "reddit.com",
        "linkedin.com",
        "substack.com",
        "wordpress.com",
        "blogspot.com",
        "medium.com",
    }
)


def normalize_host(url: str | None) -> str | None:
    """Return the registrable host of ``url``, lowercased, without ``www.``."""
    if not url:
        return None
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.hostname or "").lower()
    return host.removeprefix("www.") or None


def slugify(value: str) -> str:
    """Lowercase, hyphen-separated slug. Stable across runs for a given name."""
    return _SLUG_STRIP.sub("-", value.strip().lower()).strip("-")[:200]


class Evidence(BaseModel):
    """A single source backing a claim."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(description="Direct URL to the page supporting this claim.")
    source_type: SourceType = Field(description="What kind of source this is.")
    title: str | None = Field(default=None, description="Page or document title.")
    excerpt: str | None = Field(
        default=None,
        max_length=1000,
        description=(
            "Verbatim quote from the source supporting the claim. Do not paraphrase - "
            "this is what gets shown to a newsroom that disputes the record."
        ),
    )
    retrieved_at: dt.datetime = Field(default_factory=lambda: dt.datetime.now(dt.UTC))

    @field_validator("url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"evidence url must be an absolute http(s) URL, got {value!r}")
        return value


class CoverageClaim(BaseModel):
    """An assertion that an outlet covers a particular municipality."""

    model_config = ConfigDict(extra="forbid")

    municipality_name: str = Field(description="Town or city name exactly as the source writes it.")
    municipality_geoid: str | None = Field(
        default=None,
        description="10-digit Census GEOID. Leave null; it is resolved after extraction.",
    )
    coverage_type: CoverageType = Field(
        description=(
            "primary  = routinely covers this town's own selectboard, school board, "
            "police log. "
            "secondary = covers the town regularly but as part of a wider region. "
            "incidental = mentions the town only when something major happens."
        )
    )
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str = Field(
        max_length=500,
        description="Why this coverage type, citing what you saw on the site.",
    )


class DiscoveredOutlet(BaseModel):
    """A candidate producer found during discovery, before enrichment.

    Deliberately thin. Discovery establishes that a thing exists and is worth
    investigating; it does not attempt ownership, staffing, or audience, which
    need the outlet's own pages to get right.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=300)
    website_url: str | None = Field(
        default=None, description="Primary web presence, if it has one."
    )
    likely_medium: Medium
    home_town: str | None = Field(
        default=None, description="Maine town or city the outlet is based in, if known."
    )
    why_relevant: str = Field(
        max_length=500,
        description=(
            "One or two sentences on why this is a Maine information producer. "
            "State plainly if you are unsure it still operates."
        ),
    )
    evidence: list[Evidence] = Field(
        min_length=1,
        description=("At least one source. A candidate with no source is not a finding."),
    )
    confidence: float = Field(ge=0.0, le=1.0)

    @property
    def dedupe_key(self) -> str:
        """Stable identity key: the outlet's own domain, else its slugified name.

        Platform hosts fall back to the name, since ``facebook.com`` identifies
        the platform rather than the outlet.
        """
        host = normalize_host(self.website_url)
        if host and host not in PLATFORM_HOSTS:
            return host
        return slugify(self.name)


class EnrichedOutlet(BaseModel):
    """Full Layer A field set for one outlet, extracted from its own sources."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=300)
    website_url: str | None = None
    rss_url: str | None = None

    medium: Medium
    outlet_class: OutletClass = OutletClass.UNKNOWN
    frequency: Frequency = Frequency.UNKNOWN
    status: OutletStatus = OutletStatus.UNKNOWN

    home_town: str | None = None
    street_address: str | None = None
    postal_code: str | None = None

    ownership_name: str | None = Field(
        default=None, description="Legal owner. Null unless a source states it."
    )
    ownership_type: OwnershipType = OwnershipType.UNKNOWN

    staff_total: int | None = Field(default=None, ge=0, le=10_000)
    staff_editorial: int | None = Field(
        default=None, ge=0, le=10_000, description="Newsroom headcount only."
    )

    audience_estimate: int | None = Field(default=None, ge=0)
    audience_metric: AudienceMetric = AudienceMetric.UNKNOWN

    funding_models: list[FundingModel] = Field(default_factory=list)
    primary_topics: list[str] = Field(
        default_factory=list,
        max_length=12,
        description="Beats actually covered, lowercase (e.g. fisheries, housing, school board).",
    )
    languages: list[str] = Field(
        default_factory=list, description="ISO 639-1 codes of languages published in."
    )

    year_founded: int | None = Field(default=None, ge=1785, le=2100)
    year_closed: int | None = Field(default=None, ge=1785, le=2100)

    coverage: list[CoverageClaim] = Field(default_factory=list)
    evidence: list[Evidence] = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    unresolved: list[str] = Field(
        default_factory=list,
        description=(
            "Fields you could not determine and why. Preferred over guessing - "
            "a named gap is actionable, a wrong value is not."
        ),
    )

    @model_validator(mode="after")
    def _check_internal_consistency(self) -> EnrichedOutlet:
        """Reject combinations that are contradictory rather than merely unknown."""
        if (
            self.year_closed is not None
            and self.year_founded is not None
            and self.year_closed < self.year_founded
        ):
            raise ValueError("year_closed precedes year_founded")
        if (
            self.staff_editorial is not None
            and self.staff_total is not None
            and self.staff_editorial > self.staff_total
        ):
            raise ValueError("staff_editorial exceeds staff_total")
        if self.status == OutletStatus.CLOSED and self.year_closed is None:
            raise ValueError("status=closed requires year_closed")
        # An audience number without a unit is not usable downstream.
        if self.audience_estimate is not None and self.audience_metric == AudienceMetric.UNKNOWN:
            raise ValueError("audience_estimate requires a specific audience_metric")
        return self


class DiscoveryResult(BaseModel):
    """What the discovery node's LLM call returns."""

    model_config = ConfigDict(extra="forbid")

    outlets: list[DiscoveredOutlet] = Field(default_factory=list)
    search_notes: str = Field(
        default="",
        max_length=2000,
        description="Where you looked and what you could not find. Informs the next sweep.",
    )
    exhausted: bool = Field(
        default=False,
        description=(
            "True when further searching of this scope is unlikely to surface anything new."
        ),
    )


class ReviewDecision(BaseModel):
    """A human's verdict on a staged candidate, supplied via graph resume."""

    model_config = ConfigDict(extra="forbid")

    dedupe_key: str
    approved: bool
    reviewer: str
    note: str | None = None
