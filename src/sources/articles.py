"""Fetch article pages and extract their text.

Media Cloud gives an unprivileged key headlines and URLs but no text, so the
text comes from the publisher's own page. That makes this a crawler pointed at
small newsrooms, and it is written to behave like a polite one:

* **robots.txt is honoured**, per RFC 9309: a 4xx robots file means no rules,
  a 5xx or unreachable one means stay out.
* **One request per domain at a time**, with a pause between them. A week of a
  busy outlet is a few hundred pages; spreading them costs minutes, not hours.
* **It identifies itself** with the project's user agent, including a contact
  address when ``MNEM_CONTACT_EMAIL`` is set.

Extraction uses trafilatura, which isolates the article body from navigation,
ads and comment threads. A page that yields only a few hundred characters is
recorded as ``short``: usually a paywall or teaser, sometimes a genuinely brief
item. The pipeline geotags those from the headline and says so, rather than
treating a teaser as the article.

Text is kept locally for geotagging and is never republished; the map shows
headlines and links back to the publisher.
"""

from __future__ import annotations

import asyncio
import threading
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)

TextStatus = Literal["ok", "short", "robots", "http_error", "failed"]

# Below this, an extraction is a teaser or paywall stub more often than an
# article. Chosen against Maine outlets' metered pages, which typically leave a
# headline, a dek and a sentence or two.
MIN_ARTICLE_CHARS = 600

# lxml (under trafilatura) can free memory it never allocated when two threads
# parse HTML at once; the daily run died that way on 2026-11-17. Pages are
# parsed one at a time, which costs little next to the downloads.
PARSE_LOCK = threading.Lock()


@dataclass(frozen=True)
class FetchResult:
    story_id: str
    status: TextStatus
    http_status: int | None
    text: str | None
    detail: str | None = None

    @property
    def chars(self) -> int:
        return len(self.text or "")


def extract_text(html: str, url: str | None = None) -> str | None:
    """The article body of a page, or None if nothing article-like was found."""
    import trafilatura

    with PARSE_LOCK:
        return trafilatura.extract(
            html,
            url=url,
            include_comments=False,
            include_tables=False,
            favor_precision=True,
            deduplicate=True,
        )


def classify(text: str | None) -> TextStatus:
    return "ok" if text and len(text) >= MIN_ARTICLE_CHARS else "short"


class _Robots:
    """robots.txt per host, fetched once and cached for the run."""

    def __init__(self, client: Any, user_agent: str) -> None:
        self._client = client
        self._user_agent = user_agent
        self._parsers: dict[str, RobotFileParser | bool] = {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        async with self._locks[host]:
            if host not in self._parsers:
                self._parsers[host] = await self._load(host)
        parser = self._parsers[host]
        if isinstance(parser, bool):
            return parser
        return parser.can_fetch(self._user_agent, url)

    async def _load(self, host: str) -> RobotFileParser | bool:
        try:
            response = await self._client.get(f"{host}/robots.txt")
        except Exception as exc:
            log.info("articles.robots_unreachable", host=host, error=str(exc)[:120])
            return False
        if 400 <= response.status_code < 500:
            return True
        if response.status_code >= 500:
            return False
        parser = RobotFileParser()
        parser.parse(response.text.splitlines())
        return parser


async def fetch_all(
    stories: Iterable[dict[str, Any]],
    *,
    on_result: Callable[[FetchResult], Awaitable[None] | None] | None = None,
) -> list[FetchResult]:
    """Fetch and extract every story's URL, politely.

    ``stories`` need ``id`` and ``url``. Results are passed to ``on_result`` as
    they arrive, so an interrupted run keeps what it already fetched.
    """
    import httpx2

    by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for story in stories:
        by_domain[urlsplit(story["url"]).netloc.lower()].append(story)

    results: list[FetchResult] = []
    gate = asyncio.Semaphore(settings.news_fetch_concurrency)
    headers = {
        "User-Agent": settings.user_agent,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.8",
    }

    async with httpx2.AsyncClient(
        headers=headers,
        follow_redirects=True,
        timeout=settings.news_fetch_timeout_s,
    ) as client:
        robots = _Robots(client, settings.user_agent)

        async def one(story: dict[str, Any]) -> FetchResult:
            url = story["url"]
            if not await robots.allowed(url):
                return FetchResult(story["id"], "robots", None, None, "disallowed by robots.txt")
            try:
                response = await client.get(url)
            except Exception as exc:
                return FetchResult(story["id"], "failed", None, None, str(exc)[:200])
            if response.status_code >= 400:
                return FetchResult(
                    story["id"], "http_error", response.status_code, None, response.reason_phrase
                )
            try:
                text = await asyncio.to_thread(extract_text, response.text, str(response.url))
            except Exception as exc:
                return FetchResult(
                    story["id"], "failed", response.status_code, None, str(exc)[:200]
                )
            return FetchResult(story["id"], classify(text), response.status_code, text)

        async def domain_worker(domain: str, queue: list[dict[str, Any]]) -> None:
            # Sequential within a domain; the semaphore bounds domains in flight.
            async with gate:
                for index, story in enumerate(queue):
                    if index:
                        await asyncio.sleep(settings.news_fetch_domain_delay_s)
                    result = await one(story)
                    results.append(result)
                    if on_result is not None:
                        outcome = on_result(result)
                        if asyncio.iscoroutine(outcome):
                            await outcome
                log.info("articles.domain_done", domain=domain, pages=len(queue))

        # Busiest domains first, so the longest sequential queue is not last.
        ordered = sorted(by_domain.items(), key=lambda item: -len(item[1]))
        await asyncio.gather(*(domain_worker(domain, queue) for domain, queue in ordered))

    return results
