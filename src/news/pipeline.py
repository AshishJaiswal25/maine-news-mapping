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


def ingest(store: NewsStore, *, days: int | None = None) -> dict[str, Any]:
    """Pull every Maine story in the window from Media Cloud.

    Stories published before the new window are pruned, along with their
    downstream rows, so the database always describes exactly one window.
    Stories already stored are left alone, which is what keeps a re-run from
    re-fetching their text.
    """
    days = days or settings.news_window_days
    start, end = window_for(days)

    rows: list[dict[str, Any]] = []
    skipped_non_maine: dict[str, int] = {}
    texts: list[dict[str, Any]] = []
    seen = 0
    for story in mediacloud.iter_window(start, end):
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

    pruned = store.prune_before(start.isoformat())
    added = store.upsert_stories(rows)
    for text_row in texts:
        store.save_text(text_row)

    window = {"start": start.isoformat(), "end": end.isoformat(), "days": days}
    store.set_meta("window", window)
    store.set_meta("ingested_at", now_iso())
    summary = {
        "window": window,
        "returned": seen,
        "kept": len(rows),
        "added": added,
        "pruned": pruned,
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
