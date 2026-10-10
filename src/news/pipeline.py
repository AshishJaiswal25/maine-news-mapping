"""The news pipeline's stages: ingest, fetch text, dedup.

Geotagging lives in :mod:`src.news.geotag` because it spends money and is
always run deliberately; these three are free and safe to re-run. Each reads
what the previous stage stored and skips work already done, so running
``news run`` twice in a day re-fetches nothing.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any
from urllib.parse import urlsplit

from src.news import dedup
from src.news.outlets import is_maine_outlet, normalize_domain
from src.news.store import NewsStore, now_iso
from src.sources import articles, mediacloud
from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)


def window_for(days: int, end: dt.date | None = None) -> tuple[dt.date, dt.date]:
    """``days`` calendar dates ending today, inclusive: Media Cloud's end date is."""
    end = end or dt.date.today()
    return end - dt.timedelta(days=days - 1), end


def plan_fetch(
    today: dt.date,
    days: int,
    fetched_through: dt.date | None,
) -> tuple[dt.date, dt.date, dt.date]:
    """(keep_from, fetch_from, fetch_to) for one daily update.

    Only complete days are fetched, up to yesterday: today is still being
    published. Each day is fetched once, after it has ended, so a run on Oct 9
    fetches Oct 8 whatever time it runs. A missed run is made up by the next
    one, which fetches every complete day after ``fetched_through``.
    ``keep_from`` is the oldest day the window keeps. ``fetch_from`` later than
    ``fetch_to`` means there is nothing new to fetch.
    """
    yesterday = today - dt.timedelta(days=1)
    keep_from = yesterday - dt.timedelta(days=days - 1)
    if fetched_through is None:
        return keep_from, keep_from, yesterday
    return keep_from, max(keep_from, fetched_through + dt.timedelta(days=1)), yesterday


def _published(value: Any) -> str:
    if isinstance(value, dt.datetime | dt.date):
        return value.isoformat()
    return str(value or "")


def story_row(story: dict[str, Any]) -> dict[str, Any] | None:
    """A Media Cloud story as a ``stories`` row, or None if it is unusable."""
    url = str(story.get("url") or "").strip()
    title = str(story.get("title") or "").strip()
    if not url or not title:
        return None
    domain = normalize_domain(story.get("media_name") or urlsplit(url).netloc)
    return {
        "id": str(story.get("id")),
        "url": url,
        "url_key": dedup.url_key(url),
        "domain": domain,
        "title": title,
        "published_at": _published(story.get("publish_date")),
        "language": story.get("language"),
        "ingested_at": now_iso(),
    }


def ingest(store: NewsStore, *, days: int | None = None, full: bool = False) -> dict[str, Any]:
    """Add the newest Maine stories from Media Cloud to a rolling window.

    Only complete days not fetched before are asked for (see
    :func:`plan_fetch`); ``full`` re-fetches the whole window. Stories published before
    the window are pruned with their downstream rows, so the window never
    exceeds ``days``. Stories already stored are left alone, which is what
    keeps a re-run from re-fetching their text or paying to re-tag them.
    """
    days = days or settings.news_window_days
    previous = store.get_meta("window")
    fetched_through: dt.date | None = None
    if previous and not full and store.earliest_published() is not None:
        fetched_through = dt.date.fromisoformat(previous.get("fetched_through") or previous["end"])
        # Runs before complete-day fetching ended on the day they ran, part-way
        # through it; that day counts as fetched only up to the day before.
        ingested = store.get_meta("ingested_at")
        if "fetched_through" not in previous and ingested:
            ran_on = dt.date.fromisoformat(ingested[:10])
            fetched_through = min(fetched_through, ran_on - dt.timedelta(days=1))
    keep_from, start, end = plan_fetch(dt.date.today(), days, fetched_through)
    has_new_days = start <= end

    rows: list[dict[str, Any]] = []
    skipped_non_maine: dict[str, int] = {}
    texts: list[dict[str, Any]] = []
    seen = 0
    for story in mediacloud.iter_window(start, end) if has_new_days else ():
        seen += 1
        row = story_row(story)
        if row is None:
            continue
        if not is_maine_outlet(row["domain"]):
            skipped_non_maine[row["domain"]] = skipped_non_maine.get(row["domain"], 0) + 1
            continue
        rows.append(row)
        if settings.mediacloud_text_access and story.get("text"):
            text = str(story["text"])
            texts.append(
                {
                    "story_id": row["id"],
                    "status": articles.classify(text),
                    "source": "mediacloud",
                    "http_status": None,
                    "text": text,
                    "chars": len(text),
                    "detail": None,
                    "fetched_at": now_iso(),
                }
            )

    pruned = store.prune_before(keep_from.isoformat())
    added = store.upsert_stories(rows)
    for text_row in texts:
        store.save_text(text_row)

    # The window is what the database now holds: from its oldest kept story
    # (never before keep_from) to its newest. It grows until it spans ``days``.
    oldest, newest = store.earliest_published(), store.latest_published()
    first = max(keep_from, dt.date.fromisoformat(oldest)) if oldest else keep_from
    last = max(end, dt.date.fromisoformat(newest)) if newest else end
    through = end if has_new_days else (fetched_through or end)
    window = {
        "start": first.isoformat(),
        "end": last.isoformat(),
        "days": (last - first).days + 1,
        "fetched_through": through.isoformat(),
    }
    store.set_meta("window", window)
    store.set_meta("ingested_at", now_iso())
    summary = {
        "window": window,
        "returned": seen,
        "kept": len(rows),
        "added": added,
        "pruned": pruned,
        "fetched": [start.isoformat(), end.isoformat()] if has_new_days else None,
        "skipped_non_maine": skipped_non_maine,
        "text_from_mediacloud": len(texts),
    }
    log.info("news.ingested", **{k: v for k, v in summary.items() if k != "window"})
    return summary


def fetch_text(
    store: NewsStore, *, retry_failed: bool = False, limit: int | None = None
) -> dict[str, int]:
    """Fetch article text for every story that does not have a result yet."""
    if retry_failed:
        store.retry_failed_texts()
    pending = store.stories_needing_text()
    if limit is not None:
        pending = pending[:limit]
    if not pending:
        return {}

    counts: dict[str, int] = {}

    def save(result: articles.FetchResult) -> None:
        counts[result.status] = counts.get(result.status, 0) + 1
        store.save_text(
            {
                "story_id": result.story_id,
                "status": result.status,
                "source": "url",
                "http_status": result.http_status,
                "text": result.text,
                "chars": result.chars,
                "detail": result.detail,
                "fetched_at": now_iso(),
            }
        )

    asyncio.run(articles.fetch_all(pending, on_result=save))
    log.info("news.text_fetched", **counts)
    return counts


def group(store: NewsStore) -> dict[str, int]:
    """Recompute story groups from everything stored."""
    members = dedup.group_stories(store.stories(), store.texts())
    store.replace_groups(members)
    reasons: dict[str, int] = {}
    for _, _, reason in members:
        reasons[reason] = reasons.get(reason, 0) + 1
    return {"stories": len(members), "groups": reasons.get("canonical", 0), **reasons}
