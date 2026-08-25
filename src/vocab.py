"""Controlled vocabularies for the ecosystem map.

Pure ``StrEnum`` definitions with no storage or framework dependencies, so the
agent, the API, the MCP server, and (eventually) the ORM all classify against
one source of truth. ``src/db/enums.py`` wraps these for SQLAlchemy.

Members come from the ecosystem mapping brief. Widening a vocabulary is a
schema change once persistence lands - add the member here, then the migration.
"""

from __future__ import annotations

from enum import StrEnum


class Medium(StrEnum):
    """How an information source reaches its audience (Layer A)."""

    NEWSPAPER = "newspaper"
    DIGITAL_NATIVE = "digital_native"
    TV = "tv"
    RADIO = "radio"
    MAGAZINE = "magazine"
    NEWSLETTER = "newsletter"
    CABLE = "cable"
    PUBLIC_ACCESS = "public_access"
    # The brief flags municipal and state channels as easily-missed producers.
    MUNICIPAL_COMMS = "municipal_comms"
    STATE_COMMS = "state_comms"
    SOCIAL_ACCOUNT = "social_account"
    INFLUENCER = "influencer"
    PODCAST = "podcast"
    WIRE_SERVICE = "wire_service"
    OTHER = "other"


class OutletClass(StrEnum):
    """Institutional character, orthogonal to medium.

    A tribal outlet may be a newspaper, a radio station, or a newsletter. The
    brief calls out tribal, college, and specialty outlets as distinct
    populations worth counting separately from general-interest media.
    """

    GENERAL_INTEREST = "general_interest"
    TRIBAL = "tribal"
    COLLEGE = "college"
    SPECIALTY = "specialty"
    GOVERNMENT = "government"
    UNKNOWN = "unknown"


class Frequency(StrEnum):
    """Publication cadence."""

    CONTINUOUS = "continuous"
    DAILY = "daily"
    WEEKDAYS = "weekdays"
    SEMIWEEKLY = "semiweekly"
    WEEKLY = "weekly"
    BIWEEKLY = "biweekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    IRREGULAR = "irregular"
    UNKNOWN = "unknown"


class OwnershipType(StrEnum):
    """Who owns the outlet. Drives the ownership-concentration map."""

    INDEPENDENT = "independent"
    LOCAL_CHAIN = "local_chain"
    NATIONAL_CHAIN = "national_chain"
    PRIVATE_EQUITY = "private_equity"
    NONPROFIT = "nonprofit"
    PUBLIC_BROADCASTER = "public_broadcaster"
    GOVERNMENT = "government"
    TRIBAL_NATION = "tribal_nation"
    UNIVERSITY = "university"
    INDIVIDUAL = "individual"
    UNKNOWN = "unknown"


class FundingModel(StrEnum):
    """Revenue sources. Outlets usually have several, so this is a list field."""

    ADVERTISING = "advertising"
    SUBSCRIPTION = "subscription"
    MEMBERSHIP = "membership"
    PHILANTHROPY = "philanthropy"
    GOVERNMENT = "government"
    EVENTS = "events"
    SPONSORSHIP = "sponsorship"
    COMMERCIAL_PRINTING = "commercial_printing"
    VOLUNTEER = "volunteer"
    UNKNOWN = "unknown"


class AudienceMetric(StrEnum):
    """What an audience number actually counts.

    Recorded next to every audience figure because 5,000 print subscribers and
    5,000 social followers are not comparable, and conflating them would
    quietly corrupt the coverage heat map.
    """

    PRINT_CIRCULATION = "print_circulation"
    PAID_SUBSCRIBERS = "paid_subscribers"
    NEWSLETTER_SUBSCRIBERS = "newsletter_subscribers"
    MONTHLY_UNIQUE_VISITORS = "monthly_unique_visitors"
    BROADCAST_HOUSEHOLDS = "broadcast_households"
    WEEKLY_LISTENERS = "weekly_listeners"
    SOCIAL_FOLLOWERS = "social_followers"
    UNKNOWN = "unknown"


class OutletStatus(StrEnum):
    """Operating status. Closed rows are kept - news deserts are made of them."""

    ACTIVE = "active"
    REDUCED = "reduced"
    DORMANT = "dormant"
    CLOSED = "closed"
    MERGED = "merged"
    UNKNOWN = "unknown"


class CoverageType(StrEnum):
    """Strength of an outlet's claim on a municipality.

    ``primary`` means the outlet routinely covers that town's own civic life -
    its selectboard, school board, police log. News-desert counts use primary
    coverage only, because a regional daily mentioning a town twice a year does
    not make it covered.
    """

    PRIMARY = "primary"
    SECONDARY = "secondary"
    INCIDENTAL = "incidental"


class SourceType(StrEnum):
    """Where a recorded fact came from. Every provenance record carries one."""

    OFFICIAL_SITE = "official_site"
    PUBLIC_DATASET = "public_dataset"
    REGULATORY_FILING = "regulatory_filing"
    NEWS_ARTICLE = "news_article"
    DIRECTORY = "directory"
    AGENT_INFERENCE = "agent_inference"
    HUMAN_CURATION = "human_curation"
    SURVEY = "survey"


class CandidateStatus(StrEnum):
    """Lifecycle of an agent-discovered outlet awaiting review."""

    PENDING = "pending"
    PROMOTED = "promoted"
    REJECTED = "rejected"
    DUPLICATE = "duplicate"
    NEEDS_INFO = "needs_info"


class RunStatus(StrEnum):
    """Lifecycle of a collection run."""

    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    ABORTED_BUDGET = "aborted_budget"


class RunType(StrEnum):
    """Which pipeline a run executed."""

    DISCOVERY = "discovery"
    ENRICHMENT = "enrichment"
    RECLASSIFICATION = "reclassification"
    RESILIENCE_SCORING = "resilience_scoring"


class MuniType(StrEnum):
    """Maine's municipal forms, from the TIGER county-subdivision class code.

    Maine is unusual: roughly half its land area is unorganized territory with
    no town government at all, which is where coverage gaps concentrate.
    Preserving the distinction is substantive, not cosmetic.
    """

    CITY = "city"
    TOWN = "town"
    PLANTATION = "plantation"
    TOWNSHIP = "township"
    UNORGANIZED = "unorganized"
    RESERVATION = "reservation"
    GORE = "gore"
    OTHER = "other"
