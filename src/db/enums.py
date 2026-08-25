"""SQLAlchemy bindings for the controlled vocabularies in ``src.vocab``.

The vocabularies themselves are defined once in ``src/vocab.py`` with no
framework dependency; this module only adapts them to columns. Re-exported here
so ``models.py`` has a single import site.
"""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import Enum as SAEnum

from src.vocab import (
    AudienceMetric,
    CandidateStatus,
    CoverageType,
    Frequency,
    FundingModel,
    Medium,
    MuniType,
    OutletClass,
    OutletStatus,
    OwnershipType,
    RunStatus,
    RunType,
    SourceType,
)

__all__ = [
    "AudienceMetric",
    "CandidateStatus",
    "CoverageType",
    "Frequency",
    "FundingModel",
    "Medium",
    "MuniType",
    "OutletClass",
    "OutletStatus",
    "OwnershipType",
    "RunStatus",
    "RunType",
    "SourceType",
    "sa_enum",
]


def sa_enum(enum_cls: type[StrEnum], name: str) -> SAEnum:
    """Build a VARCHAR + CHECK column type from a StrEnum.

    Not a native Postgres enum: adding a value to one requires ``ALTER TYPE``
    outside a transaction, which makes migrations non-atomic. A CHECK
    constraint is plain, reversible DDL. Since this vocabulary will grow as
    Layers B-F land, that tradeoff is worth making.

    ``values_callable`` stores the enum *values* (lowercase slugs) rather than
    the Python member *names*, so the database reads cleanly for an analyst
    querying it directly in QGIS or psql.
    """
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda cls: [member.value for member in cls],
        length=48,
    )
