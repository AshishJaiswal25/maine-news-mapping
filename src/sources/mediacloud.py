"""Media Cloud connector, scoped to Maine.

Media Cloud is an open news archive administered by a consortium that includes
Northeastern. It holds two things this project needs: a directory of catalogued
sources, and an archive of published stories searchable by source and keyword.

Every call here is scoped to one collection - "Maine, United States - State &
Local" - so nothing outside Maine's own outlets can enter a result. A national
paper mentioning a Maine town is not evidence that the town has local news, and
letting those stories in would inflate coverage exactly where it matters least.

**What this is not.** These rows are a third-party index, not our reviewed
registry. Media Cloud crawls what it crawls: the Press Herald is thoroughly
indexed, a Washington County weekly may not be there at all. So a low mention
count is not evidence of low coverage, and every row returned from here is
labelled with its origin. Conflating this with reviewed data would defeat the
guarantee the rest of the read side exists to provide.

Two operational constraints shape the API below:

* **Two requests per minute.** Enough for a question or two in a conversation,
  nowhere near enough for a 529-town sweep. Bulk measurement has to be a
  background job, not a live fetch.
* **No full text.** Media Cloud returns metadata and URLs, not article bodies.
  That is a feature here: mention counts need no text, so there is nothing to
  store and no copyright question.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)

# "Maine, United States - State & Local" - 68 sources at time of writing.
# Configurable, because collections are curated upstream and can be revised.
DEFAULT_MAINE_COLLECTION = 38381370

# Media Cloud throttles hard. Surfaced as a constant so callers can reason about
# it rather than discovering it as an opaque failure mid-answer.
REQUESTS_PER_MINUTE = 2

DEFAULT_WINDOW_DAYS = 180
MAX_WINDOW_DAYS = 3650
MAX_STORIES = 50

# Attached to every row. The read side must never present an external index as
# though it were the reviewed registry.
PROVENANCE = "Media Cloud archive (indexed Maine sources only)"


class MediaCloudNotConfiguredError(RuntimeError):
    """Raised when no API key is available."""


class MediaCloudError(RuntimeError):
    """Raised when the archive cannot be queried."""


@dataclass(frozen=True)
class StoryRow:
    """One story, flattened for display."""

    title: str
    source: str
    published: str
    url: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "source": self.source,
            "published": self.published,
            "url": self.url,
            "from": PROVENANCE,
        }


def is_configured() -> bool:
    return bool(settings.mediacloud_api_key)


def _require_key() -> str:
    if not settings.mediacloud_api_key:
        raise MediaCloudNotConfiguredError(
            "MNEM_MEDIACLOUD_API_KEY is not set. Register free at "
            "https://search.mediacloud.org/ and add the key to .env."
        )
    return settings.mediacloud_api_key


def _search_api() -> Any:
    # Imported lazily: the package pulls in request machinery that the CLI's
    # --help path should not pay for.
    import mediacloud.api

    return mediacloud.api.SearchApi(_require_key())


def _directory_api() -> Any:
    import mediacloud.api

    return mediacloud.api.DirectoryApi(_require_key())


def _window(days: int) -> tuple[dt.date, dt.date]:
    """Clamp a day count into a (start, end) date pair."""
    bounded = max(1, min(days, MAX_WINDOW_DAYS))
    end = dt.date.today()
    return end - dt.timedelta(days=bounded), end


def _collection() -> int:
    return settings.mediacloud_collection_id or DEFAULT_MAINE_COLLECTION


def search_stories(query: str, *, days: int = DEFAULT_WINDOW_DAYS) -> list[StoryRow]:
    """Recent Maine stories matching ``query``.

    Only the first page is taken. The archive returns hundreds of matches for a
    common term and a chat answer cannot use them; the count is what carries the
    signal, and :func:`count_stories` reports it exactly.
    """
    start, end = _window(days)
    api = _search_api()

    try:
        page, _token = api.story_list(
            query, start_date=start, end_date=end, collection_ids=[_collection()]
        )
    except Exception as exc:
        raise MediaCloudError(f"Media Cloud story search failed: {exc}") from exc

    rows = [
        StoryRow(
            title=str(story.get("title") or "(untitled)"),
            source=str(story.get("media_name") or "unknown"),
            published=str(story.get("publish_date") or ""),
            url=str(story.get("url") or ""),
        )
        for story in page[:MAX_STORIES]
    ]
    log.info("mediacloud.search", query=query[:120], days=days, rows=len(rows))
    return rows


def count_stories(query: str, *, days: int = DEFAULT_WINDOW_DAYS) -> int:
    """How many Maine stories match ``query`` in the window."""
    start, end = _window(days)
    api = _search_api()

    try:
        result = api.story_count(
            query, start_date=start, end_date=end, collection_ids=[_collection()]
        )
    except Exception as exc:
        raise MediaCloudError(f"Media Cloud story count failed: {exc}") from exc

    total = int(result.get("total", 0)) if isinstance(result, dict) else int(result or 0)
    log.info("mediacloud.count", query=query[:120], days=days, total=total)
    return total


# The API caps a page at 1000. Anything smaller spends one of very few
# requests per minute on less data.
PAGE_SIZE = 1000

# Matching the documented limit exactly still trips 429s, so back off hard.
RATE_LIMIT_BACKOFF_S = (30, 60, 90, 120)


def _is_rate_limited(exc: Exception) -> bool:
    text = str(exc).lower()
    return "429" in text or "rate limit" in text


# Failures that clear up on their own: Media Cloud answering slowly (Oct 23's
# run died on one 60-second read timeout), a dropped connection, or a gateway
# error while the service restarts. Worth the same waits as a rate limit.
_TRANSIENT = ("timed out", "timeout", "connection", "502", "503", "504")


def _is_transient(exc: Exception) -> bool:
    text = str(exc).lower()
    return _is_rate_limited(exc) or any(marker in text for marker in _TRANSIENT)


def iter_window(
    start: dt.date, end: dt.date, *, expanded: bool | None = None
) -> Iterator[dict[str, Any]]:
    """Every story in the Maine collection between two dates, raw.

    This is the bulk path behind the news pipeline, distinct from the
    chat-sized :func:`search_stories`. It pages at the maximum size and sleeps
    through 429s, so a week (a few thousand stories, a handful of pages) runs
    unattended inside the two-per-minute limit.

    ``expanded`` asks for article text. It defaults to
    ``settings.mediacloud_text_access`` because an unprivileged key gets a 403
    for it, and that should be a configuration decision, not a crash mid-run.
    """
    import time

    want_text = settings.mediacloud_text_access if expanded is None else expanded
    api = _search_api()
    token: str | None = None
    page = 0

    while True:
        for attempt, wait in enumerate((*RATE_LIMIT_BACKOFF_S, None)):
            try:
                stories, token = api.story_list(
                    "*",
                    start_date=start,
                    end_date=end,
                    collection_ids=[_collection()],
                    page_size=PAGE_SIZE,
                    pagination_token=token,
                    expanded=want_text,
                )
                break
            except Exception as exc:
                if wait is None or not _is_transient(exc):
                    raise MediaCloudError(f"Media Cloud story listing failed: {exc}") from exc
                event = "mediacloud.rate_limited" if _is_rate_limited(exc) else "mediacloud.retry"
                log.info(event, attempt=attempt + 1, sleep_s=wait, error=str(exc)[:200])
                time.sleep(wait)

        page += 1
        log.info("mediacloud.page", page=page, stories=len(stories))
        yield from stories
        if not token or not stories:
            return


def list_sources() -> list[dict[str, Any]]:
    """The catalogued Maine sources.

    Useful as an independent census: a source listed here and absent from our
    registry is a measurable gap in collection, not a judgement call.
    """
    api = _directory_api()
    try:
        response = api.source_list(collection_id=_collection(), limit=100)
    except Exception as exc:
        raise MediaCloudError(f"Media Cloud source listing failed: {exc}") from exc

    rows = [
        {
            "domain": source.get("name"),
            "label": source.get("label") or source.get("name"),
            "from": PROVENANCE,
        }
        for source in response.get("results", [])
    ]
    log.info("mediacloud.sources", count=len(rows))
    return rows
