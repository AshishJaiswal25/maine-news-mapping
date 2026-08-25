"""Database layer - PARKED.

A draft PostGIS schema for Layer A lives in ``models.py`` (with ``base.py`` for
declarative conventions). It is **not wired up**: the project targets an
existing PostGIS deployment whose real schema has not been reconciled with this
draft yet, so nothing imports from here at runtime.

Persistence is reached through ``src.agent.repository.Repository`` instead. When
the real schema is settled, add a ``PostgresRepository`` implementing that
protocol; the agent, MCP server, and API need no changes.

Nothing is exported deliberately - importing ``Base`` or the ORM models by
accident would pull SQLAlchemy into code paths that should stay storage-neutral.
"""

__all__: list[str] = []
