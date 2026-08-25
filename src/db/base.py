"""Declarative base and shared column conventions."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Explicit constraint naming so Alembic autogenerate produces stable,
# reviewable migration diffs instead of database-assigned random names.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Base class for all ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    def to_dict(self) -> dict[str, Any]:
        """Shallow dict of mapped columns. Geometry columns are excluded."""
        from geoalchemy2 import Geometry

        return {
            column.name: getattr(self, column.name)
            for column in self.__table__.columns
            if not isinstance(column.type, Geometry)
        }


class TimestampMixin:
    """``created_at`` / ``updated_at``, both maintained server-side.

    Server-side defaults rather than Python defaults so rows written by ETL,
    the agent, and manual SQL all get consistent timestamps from one clock.
    """

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class UUIDPrimaryKeyMixin:
    """A client-generatable UUID primary key.

    UUIDs rather than serials because the agent stages candidate rows and needs
    to reference them across process boundaries before a commit lands.
    """

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
