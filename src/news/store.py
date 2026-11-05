"""SQLite store for the news pipeline.

One file, ``data/news/news.db``, one table per stage, so every stage is
re-runnable on its own and none repeats the work of the one before it:

    stories        what Media Cloud returned, one row per outlet copy
    article_texts  what fetching each URL produced, including failures
    group_members  which copies dedup merged into one story
    geotag_runs    one Claude call per story group, with its usage and cost
    geotags        the places a run found that the gazetteer could resolve
    topic_runs     one topic classification per story group
    story_topics   the main topic and any secondary topics it found

Failures are rows, not absences. A paywalled article, a robots.txt refusal and
a place name the gazetteer could not resolve are all recorded with the reason,
because "we tried and it failed" and "we never tried" lead to different next
steps and must not look the same.

SQLite rather than the project's parked PostGIS: this is a reproducible,
rebuildable cache of an external archive for one window, not the registry.
The database holds article text, so it is gitignored with the rest of
``data/news``; nothing in it is republished, only counts and links.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.config import REPO_ROOT

DEFAULT_NEWS_DB = REPO_ROOT / "data" / "news" / "news.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS stories (
    id            TEXT PRIMARY KEY,      -- Media Cloud story id
    url           TEXT NOT NULL,
    url_key       TEXT NOT NULL,         -- normalized for dedup
    domain        TEXT NOT NULL,
    title         TEXT NOT NULL,
    published_at  TEXT NOT NULL,         -- ISO date or datetime, as Media Cloud gave it
    language      TEXT,
    ingested_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stories_domain    ON stories(domain);
CREATE INDEX IF NOT EXISTS idx_stories_published ON stories(published_at);

CREATE TABLE IF NOT EXISTS article_texts (
    story_id    TEXT PRIMARY KEY REFERENCES stories(id) ON DELETE CASCADE,
    status      TEXT NOT NULL,   -- ok | short | robots | http_error | failed
    source      TEXT NOT NULL,   -- url | mediacloud
    http_status INTEGER,
    text        TEXT,
    chars       INTEGER NOT NULL DEFAULT 0,
    detail      TEXT,
    fetched_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_members (
    story_id   TEXT PRIMARY KEY REFERENCES stories(id) ON DELETE CASCADE,
    group_id   TEXT NOT NULL,          -- the canonical member's story id
    reason     TEXT NOT NULL           -- canonical | url | title | text
);
CREATE INDEX IF NOT EXISTS idx_members_group ON group_members(group_id);

CREATE TABLE IF NOT EXISTS geotag_runs (
    group_id       TEXT PRIMARY KEY,
    status         TEXT NOT NULL,      -- ok | refused | errored
    model          TEXT NOT NULL,
    scope          TEXT,               -- local | regional | statewide | national | not_maine
    input_basis    TEXT NOT NULL,      -- full_text | headline_only
    raw            TEXT,               -- the model's JSON, verbatim
    unresolved     TEXT,               -- JSON list of names the gazetteer rejected
    input_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd       REAL NOT NULL DEFAULT 0,
    batch_id       TEXT,
    tagged_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS geotags (
    group_id    TEXT NOT NULL,
    geoid       TEXT NOT NULL,
    role        TEXT NOT NULL,          -- primary | mentioned
    name        TEXT NOT NULL,          -- as the model wrote it
    evidence    TEXT,                   -- short quote from the article
    PRIMARY KEY (group_id, geoid)
);
CREATE INDEX IF NOT EXISTS idx_geotags_geoid ON geotags(geoid);

-- Topics normally come from the geotag call itself (via = 'geotag', cost
-- carried by geotag_runs); groups geotagged before topics existed get them from
-- a topics-only call (via = 'topics', cost recorded here).
CREATE TABLE IF NOT EXISTS topic_runs (
    group_id       TEXT PRIMARY KEY,
    status         TEXT NOT NULL,      -- ok | refused | errored
    via            TEXT NOT NULL,      -- geotag | topics
    model          TEXT NOT NULL,
    input_basis    TEXT NOT NULL,
    raw            TEXT,
    input_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd       REAL NOT NULL DEFAULT 0,
    batch_id       TEXT,
    tagged_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS story_topics (
    group_id    TEXT NOT NULL,
    topic       TEXT NOT NULL,
    role        TEXT NOT NULL,          -- main | also
    PRIMARY KEY (group_id, topic)
);
CREATE INDEX IF NOT EXISTS idx_story_topics_topic ON story_topics(topic);

CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class NewsStore:
    """Thin, explicit SQL over one SQLite file."""

    def __init__(self, path: Path | None = None) -> None:
        from src.utils.config import settings

        self.path = path or settings.news_db_path or DEFAULT_NEWS_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def exists(self) -> bool:
        return self.path.exists()

    # --- meta ----------------------------------------------------------------

    def set_meta(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    # --- stories -------------------------------------------------------------

    def upsert_stories(self, rows: Iterable[dict[str, Any]]) -> int:
        """Insert stories, leaving existing rows (and their downstream work) intact."""
        count = 0
        with self._connect() as conn:
            for row in rows:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO stories"
                    "(id, url, url_key, domain, title, published_at, language, ingested_at) "
                    "VALUES (:id, :url, :url_key, :domain, :title, :published_at, :language, "
                    ":ingested_at)",
                    row,
                )
                count += cursor.rowcount
        return count

    def earliest_published(self) -> str | None:
        """The oldest publication date stored, as an ISO date."""
        with self._connect() as conn:
            row = conn.execute("SELECT MIN(substr(published_at, 1, 10)) FROM stories").fetchone()
        return row[0] if row and row[0] else None

    def latest_published(self) -> str | None:
        """The newest publication date stored, as an ISO date."""
        with self._connect() as conn:
            row = conn.execute("SELECT MAX(substr(published_at, 1, 10)) FROM stories").fetchone()
        return row[0] if row and row[0] else None

    def stories(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM stories ORDER BY published_at, id").fetchall()
        return [dict(row) for row in rows]

    def prune_before(self, start: str) -> int:
        """Delete stories published before ``start`` (ISO date) and their rows."""
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM stories WHERE substr(published_at, 1, 10) < ?", (start,)
            )
            pruned = cursor.rowcount
            if pruned:
                conn.execute(
                    "DELETE FROM group_members WHERE story_id NOT IN (SELECT id FROM stories)"
                )
        return pruned

    def clear_window(self) -> None:
        """Drop every row. Used when re-ingesting a different window."""
        with self._connect() as conn:
            for table in (
                "story_topics",
                "topic_runs",
                "geotags",
                "geotag_runs",
                "group_members",
                "article_texts",
                "stories",
            ):
                conn.execute(f"DELETE FROM {table}")

    # --- article text ----------------------------------------------------------

    def stories_needing_text(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT s.* FROM stories s LEFT JOIN article_texts t ON t.story_id = s.id "
                "WHERE t.story_id IS NULL ORDER BY s.domain, s.published_at"
            ).fetchall()
        return [dict(row) for row in rows]

    def save_text(self, row: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO article_texts"
                "(story_id, status, source, http_status, text, chars, detail, fetched_at) "
                "VALUES (:story_id, :status, :source, :http_status, :text, :chars, :detail, "
                ":fetched_at) "
                "ON CONFLICT(story_id) DO UPDATE SET status = excluded.status, "
                "source = excluded.source, http_status = excluded.http_status, "
                "text = excluded.text, chars = excluded.chars, detail = excluded.detail, "
                "fetched_at = excluded.fetched_at",
                row,
            )

    def retry_failed_texts(self) -> int:
        """Forget non-ok fetches so the next fetch run tries them again."""
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM article_texts WHERE status NOT IN ('ok', 'robots')")
        return cursor.rowcount

    def texts(self) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM article_texts").fetchall()
        return {row["story_id"]: dict(row) for row in rows}

    # --- dedup -----------------------------------------------------------------

    def replace_groups(self, members: list[tuple[str, str, str]]) -> None:
        """Replace the grouping wholesale. (story_id, group_id, reason) triples.

        Geotags are keyed by group id, which is the canonical member's story id.
        A regrouping that keeps a group's canonical member keeps its geotag; one
        that changes it orphans the old tag, which ``geotag`` then re-runs.
        """
        with self._connect() as conn:
            conn.execute("DELETE FROM group_members")
            conn.executemany(
                "INSERT INTO group_members(story_id, group_id, reason) VALUES (?, ?, ?)",
                members,
            )
            # Tags for groups that no longer exist would be counted on the map
            # against stories now owned by a different group.
            for table in ("geotags", "geotag_runs", "story_topics", "topic_runs"):
                conn.execute(
                    f"DELETE FROM {table} WHERE group_id NOT IN "
                    "(SELECT DISTINCT group_id FROM group_members)"
                )

    def groups(self) -> list[dict[str, Any]]:
        """One row per group: the canonical story plus every member's outlet."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT m.group_id, m.reason, s.* FROM group_members m "
                "JOIN stories s ON s.id = m.story_id ORDER BY m.group_id, s.published_at"
            ).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            entry = grouped.setdefault(
                row["group_id"], {"group_id": row["group_id"], "members": []}
            )
            member = dict(row)
            entry["members"].append(member)
            if row["reason"] == "canonical":
                entry["canonical"] = member
        return list(grouped.values())

    def group_days(self) -> dict[str, str]:
        """Each group's day: its canonical story's date, the one its listing shows."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT m.group_id, substr(s.published_at, 1, 10) AS day FROM group_members m "
                "JOIN stories s ON s.id = m.story_id WHERE m.reason = 'canonical'"
            ).fetchall()
        return {row["group_id"]: row["day"] for row in rows}

    # --- geotags ---------------------------------------------------------------

    def groups_needing_geotag(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT m.group_id FROM group_members m "
                "LEFT JOIN geotag_runs r ON r.group_id = m.group_id AND r.status = 'ok' "
                "WHERE r.group_id IS NULL ORDER BY m.group_id"
            ).fetchall()
        return [row["group_id"] for row in rows]

    def save_geotag(self, run: dict[str, Any], tags: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM geotags WHERE group_id = ?", (run["group_id"],))
            conn.execute(
                "INSERT INTO geotag_runs"
                "(group_id, status, model, scope, input_basis, raw, unresolved, input_tokens, "
                "output_tokens, cache_read_tokens, cost_usd, batch_id, tagged_at) "
                "VALUES (:group_id, :status, :model, :scope, :input_basis, :raw, :unresolved, "
                ":input_tokens, :output_tokens, :cache_read_tokens, :cost_usd, :batch_id, "
                ":tagged_at) "
                "ON CONFLICT(group_id) DO UPDATE SET status = excluded.status, "
                "model = excluded.model, scope = excluded.scope, "
                "input_basis = excluded.input_basis, raw = excluded.raw, "
                "unresolved = excluded.unresolved, input_tokens = excluded.input_tokens, "
                "output_tokens = excluded.output_tokens, "
                "cache_read_tokens = excluded.cache_read_tokens, cost_usd = excluded.cost_usd, "
                "batch_id = excluded.batch_id, tagged_at = excluded.tagged_at",
                run,
            )
            conn.executemany(
                "INSERT OR REPLACE INTO geotags(group_id, geoid, role, name, evidence) "
                "VALUES (:group_id, :geoid, :role, :name, :evidence)",
                tags,
            )

    def geotag_runs(self) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM geotag_runs").fetchall()
        return {row["group_id"]: dict(row) for row in rows}

    def geotags(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM geotags").fetchall()
        return [dict(row) for row in rows]

    # --- topics ----------------------------------------------------------------

    def groups_needing_topics(self) -> list[str]:
        """Geotagged groups with no topics yet: the backfill's work list.

        Groups not yet geotagged are left out on purpose. The geotag call
        classifies them too, so a topics-only call now would be paid twice.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT g.group_id FROM geotag_runs g "
                "LEFT JOIN topic_runs t ON t.group_id = g.group_id AND t.status = 'ok' "
                "WHERE g.status = 'ok' AND t.group_id IS NULL "
                "AND g.group_id IN (SELECT group_id FROM group_members) "
                "ORDER BY g.group_id"
            ).fetchall()
        return [row["group_id"] for row in rows]

    def save_topics(self, run: dict[str, Any], main: str | None, also: list[str]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM story_topics WHERE group_id = ?", (run["group_id"],))
            conn.execute(
                "INSERT INTO topic_runs"
                "(group_id, status, via, model, input_basis, raw, input_tokens, output_tokens, "
                "cache_read_tokens, cost_usd, batch_id, tagged_at) "
                "VALUES (:group_id, :status, :via, :model, :input_basis, :raw, :input_tokens, "
                ":output_tokens, :cache_read_tokens, :cost_usd, :batch_id, :tagged_at) "
                "ON CONFLICT(group_id) DO UPDATE SET status = excluded.status, "
                "via = excluded.via, model = excluded.model, "
                "input_basis = excluded.input_basis, raw = excluded.raw, "
                "input_tokens = excluded.input_tokens, output_tokens = excluded.output_tokens, "
                "cache_read_tokens = excluded.cache_read_tokens, cost_usd = excluded.cost_usd, "
                "batch_id = excluded.batch_id, tagged_at = excluded.tagged_at",
                run,
            )
            if main is not None:
                conn.executemany(
                    "INSERT OR REPLACE INTO story_topics(group_id, topic, role) VALUES (?, ?, ?)",
                    [(run["group_id"], main, "main")]
                    + [(run["group_id"], topic, "also") for topic in also],
                )

    def topic_runs(self) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM topic_runs").fetchall()
        return {row["group_id"]: dict(row) for row in rows}

    def story_topics(self) -> dict[str, dict[str, Any]]:
        """group_id -> {"main": topic, "also": [topics]} for classified groups."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT group_id, topic, role FROM story_topics ORDER BY group_id, topic"
            ).fetchall()
        topics: dict[str, dict[str, Any]] = {}
        for row in rows:
            entry = topics.setdefault(row["group_id"], {"main": None, "also": []})
            if row["role"] == "main":
                entry["main"] = row["topic"]
            else:
                entry["also"].append(row["topic"])
        return topics

    # --- spend ledger ----------------------------------------------------------

    def add_spend(self, usd: float, *, month: str | None = None) -> None:
        """Record money spent. Never decremented: runs can be deleted, spend cannot."""
        by_month = self._spend_by_month()
        key = month or datetime.now(UTC).strftime("%Y-%m")
        by_month[key] = by_month.get(key, 0.0) + usd
        self.set_meta("spend_by_month", by_month)
        self.set_meta("geotag_spent_usd", self.spent_usd() + usd)

    def _spend_by_month(self) -> dict[str, float]:
        stored = self.get_meta("spend_by_month")
        if stored is None:
            # Ledgers from before the monthly cap: everything so far is taken
            # to have been spent this month, which errs toward stopping early.
            stored = {datetime.now(UTC).strftime("%Y-%m"): self.spent_usd()}
        return {key: float(value) for key, value in stored.items()}

    def spent_this_month(self) -> float:
        """Spend in the current calendar month (UTC): what the cap is checked against."""
        return self._spend_by_month().get(datetime.now(UTC).strftime("%Y-%m"), 0.0)

    def spent_usd(self) -> float:
        """Total model spend for this database (geotags and topics), including
        runs since deleted. One ledger, so one cap covers both calls."""
        with self._connect() as conn:
            recorded = conn.execute(
                "SELECT (SELECT COALESCE(SUM(cost_usd), 0) FROM geotag_runs) "
                "+ (SELECT COALESCE(SUM(cost_usd), 0) FROM topic_runs)"
            ).fetchone()[0]
        return max(float(self.get_meta("geotag_spent_usd", 0.0)), float(recorded))

    # --- reporting -------------------------------------------------------------

    def counts(self) -> dict[str, Any]:
        with self._connect() as conn:
            one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
            return {
                "stories": one("SELECT COUNT(*) FROM stories"),
                "outlets": one("SELECT COUNT(DISTINCT domain) FROM stories"),
                "text": {
                    row["status"]: row["n"]
                    for row in conn.execute(
                        "SELECT status, COUNT(*) AS n FROM article_texts GROUP BY status"
                    )
                },
                "groups": one("SELECT COUNT(DISTINCT group_id) FROM group_members"),
                "merged_copies": one(
                    "SELECT COUNT(*) FROM group_members WHERE reason != 'canonical'"
                ),
                "geotag_runs": {
                    row["status"]: row["n"]
                    for row in conn.execute(
                        "SELECT status, COUNT(*) AS n FROM geotag_runs GROUP BY status"
                    )
                },
                "geotag_cost_usd": round(self.spent_usd(), 4),
                "tagged_places": one("SELECT COUNT(*) FROM geotags"),
                "topic_runs": {
                    row["status"]: row["n"]
                    for row in conn.execute(
                        "SELECT status, COUNT(*) AS n FROM topic_runs GROUP BY status"
                    )
                },
            }

    def counts_between(self, start: str, end: str) -> dict[str, Any]:
        """``counts`` for the groups whose day falls between two dates, inclusive.

        A group comes whole, every copy with it, so stories still equal distinct
        stories plus merged copies. Spend stays the window's: it was paid once.
        """
        period = (
            "WITH g AS (SELECT m.group_id FROM group_members m "
            "JOIN stories s ON s.id = m.story_id WHERE m.reason = 'canonical' "
            "AND substr(s.published_at, 1, 10) BETWEEN :start AND :end), "
            "members AS (SELECT s.* FROM group_members m JOIN g ON g.group_id = m.group_id "
            "JOIN stories s ON s.id = m.story_id) "
        )
        days = {"start": start, "end": end}
        with self._connect() as conn:
            one = lambda sql: conn.execute(period + sql, days).fetchone()[0]  # noqa: E731
            by_status = lambda sql: {  # noqa: E731
                row["status"]: row["n"] for row in conn.execute(period + sql, days)
            }
            stories = one("SELECT COUNT(*) FROM members")
            groups = one("SELECT COUNT(*) FROM g")
            return {
                "stories": stories,
                "outlets": one("SELECT COUNT(DISTINCT domain) FROM members"),
                "text": by_status(
                    "SELECT t.status, COUNT(*) AS n FROM members "
                    "JOIN article_texts t ON t.story_id = members.id GROUP BY t.status"
                ),
                "groups": groups,
                "merged_copies": stories - groups,
                "geotag_runs": by_status(
                    "SELECT r.status, COUNT(*) AS n FROM geotag_runs r "
                    "JOIN g ON g.group_id = r.group_id GROUP BY r.status"
                ),
                "geotag_cost_usd": round(self.spent_usd(), 4),
                "tagged_places": one(
                    "SELECT COUNT(*) FROM geotags t JOIN g ON g.group_id = t.group_id"
                ),
                "topic_runs": by_status(
                    "SELECT r.status, COUNT(*) AS n FROM topic_runs r "
                    "JOIN g ON g.group_id = r.group_id GROUP BY r.status"
                ),
            }
