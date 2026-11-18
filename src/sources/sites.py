"""Collect recent articles straight from outlets' own websites.

For outlets Media Cloud does not collect: it lists many Maine outlets whose
feeds it stopped reading years ago, and has never heard of others. This is the
polite crawler of :mod:`src.sources.articles` pointed at a site rather than at
a list of URLs, so it first has to find the site's recent articles:

1. **robots.txt.** A 404 means no rules; a 401 or 403 means the site turns
   crawlers away, and a 5xx or no answer means stay out. A Crawl-delay longer
   than our pause replaces it, and the sitemaps it names are noted.
2. **Feeds** the outlet's page advertises (``<link rel="alternate">``), else
   the usual ``/feed/`` (WordPress) and ``/rss``.
3. **Sitemaps**, when there is no feed, or the feed is too short to reach back
   to the start of the period: those robots.txt names, else
   ``/sitemap_index.xml`` and ``/sitemap.xml``, newest child sitemaps first.

Each article found that way is fetched, its text extracted, and kept if it was
published in the period. Requests to a site go one at a time with a pause. A
site that answers 403 or 429 is left alone for the rest of the run, never
retried under another guise.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

from src.sources.articles import PARSE_LOCK, classify, extract_text
from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)

MAINE = ZoneInfo("America/New_York")
FEED_TYPES = ("application/rss+xml", "application/atom+xml")
FALLBACK_FEEDS = ("/feed/", "/rss")
FALLBACK_SITEMAPS = ("/sitemap_index.xml", "/sitemap.xml")
MAX_FEEDS = 4
MAX_CHILD_SITEMAPS = 4
# A feed without dates is followed only this far; the page's own date decides.
MAX_UNDATED = 20
MAX_ARTICLES = 400
LASTMOD_GIVE_UP = 15
STOP_STATUSES = (403, 429)
NOT_PAGES = re.compile(r"\.(pdf|jpe?g|png|gif|webp|mp3|mp4|m4a|wav|zip|docx?|xlsx?)$", re.I)
# Child sitemaps worth reading for articles, and ones that never hold them.
ARTICLE_SITEMAP = re.compile(r"post|news|article|stor(y|ies)|blog", re.I)
OTHER_SITEMAP = re.compile(r"page|categor|tag|author|attachment|product|image|video", re.I)


@dataclass(frozen=True)
class Entry:
    """An article a feed or sitemap lists."""

    url: str
    title: str | None
    published: dt.date | None
    # feed, sitemap (a news sitemap's publication date) or lastmod (a sitemap's
    # modification date, which only says the article is no older than that).
    source: str


@dataclass
class SiteReport:
    site: str
    outlets: str
    status: str = "ok"
    robots: str = ""
    feeds: list[str] = field(default_factory=list)
    sitemaps: list[str] = field(default_factory=list)
    listed: int = 0
    fetched: int = 0
    kept: int = 0
    note: str = ""

    def as_row(self) -> dict[str, Any]:
        return {
            "site": self.site,
            "outlets": self.outlets,
            "status": self.status,
            "robots": self.robots,
            "feeds": " ".join(self.feeds),
            "sitemaps": " ".join(self.sitemaps),
            "listed": self.listed,
            "fetched": self.fetched,
            "kept": self.kept,
            "note": self.note,
        }


# --- parsing -------------------------------------------------------------------------


def parse_date(value: str | None) -> dt.date | None:
    """A feed's or sitemap's date, as the day it was in Maine."""
    if not value or not value.strip():
        return None
    value = value.strip()
    when: dt.datetime | None = None
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            when = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            match = re.match(r"\d{4}-\d{2}-\d{2}", value)
            return dt.date.fromisoformat(match.group()) if match else None
    if when.tzinfo is None:
        return when.date()
    return when.astimezone(MAINE).date()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(element: ET.Element, *names: str) -> str | None:
    for child in element:
        if _local(child.tag) in names and (child.text or "").strip():
            return (child.text or "").strip()
    return None


def parse_feed(xml: bytes | str, base: str) -> list[Entry]:
    """The items of an RSS or Atom feed."""
    entries: list[Entry] = []
    for element in ET.fromstring(xml).iter():
        name = _local(element.tag)
        if name == "item":
            link = _text(element, "link")
            guid = _text(element, "guid")
            if not link and guid and guid.startswith("http"):
                link = guid
            date = _text(element, "pubDate", "date", "published", "updated")
        elif name == "entry":
            link = next(
                (
                    child.get("href")
                    for child in element
                    if _local(child.tag) == "link"
                    and child.get("rel", "alternate") == "alternate"
                    and child.get("href")
                ),
                None,
            )
            date = _text(element, "published", "updated")
        else:
            continue
        if link:
            entries.append(
                Entry(urljoin(base, link), _text(element, "title"), parse_date(date), "feed")
            )
    return entries


def parse_sitemap(
    xml: bytes | str, base: str
) -> tuple[list[tuple[str, dt.date | None]], list[Entry]]:
    """A sitemap's child sitemaps (with their lastmod) and the pages it lists."""
    root = ET.fromstring(xml)
    children: list[tuple[str, dt.date | None]] = []
    entries: list[Entry] = []
    if _local(root.tag) == "sitemapindex":
        for sitemap in root:
            loc = _text(sitemap, "loc")
            if loc:
                children.append((urljoin(base, loc), parse_date(_text(sitemap, "lastmod"))))
    elif _local(root.tag) == "urlset":
        for url in root:
            loc = _text(url, "loc")
            if not loc:
                continue
            published = title = None
            for node in url.iter():
                if _local(node.tag) == "publication_date":
                    published = parse_date(node.text)
                elif _local(node.tag) == "title" and node is not url:
                    title = (node.text or "").strip() or None
            if published is not None:
                entries.append(Entry(urljoin(base, loc), title, published, "sitemap"))
            else:
                lastmod = parse_date(_text(url, "lastmod"))
                entries.append(Entry(urljoin(base, loc), title, lastmod, "lastmod"))
    return children, entries


def pick_child_sitemaps(children: list[tuple[str, dt.date | None]], since: dt.date) -> list[str]:
    """The child sitemaps most likely to list the period's articles, newest first."""
    usable = [(url, mod) for url, mod in children if not OTHER_SITEMAP.search(urlsplit(url).path)]
    dated = [(url, mod) for url, mod in usable if mod is not None]
    if dated:
        recent = sorted((c for c in dated if c[1] >= since), key=lambda c: c[1], reverse=True)
        return [url for url, _ in recent[:MAX_CHILD_SITEMAPS]]
    # No dates to go by: the article-like ones, last first, since numbered
    # sitemaps (post-sitemap3.xml) put the newest posts in the last one.
    named = [url for url, _ in usable if ARTICLE_SITEMAP.search(urlsplit(url).path)]
    return list(reversed(named or [url for url, _ in usable]))[:MAX_CHILD_SITEMAPS]


class _FeedLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "link":
            return
        attr = {key: value or "" for key, value in attrs}
        rel = attr.get("rel", "").lower().split()
        if "alternate" in rel and attr.get("type", "").lower() in FEED_TYPES and attr.get("href"):
            self.links.append(attr["href"])


def feed_links(html: str, base: str) -> list[str]:
    """Feeds a page advertises, without WordPress's comment feeds."""
    parser = _FeedLinks()
    # A broken page still advertises what was read before the break.
    with contextlib.suppress(Exception):
        parser.feed(html)
    links: list[str] = []
    for href in parser.links:
        url = urljoin(base, href)
        if "comments/feed" not in url and url not in links:
            links.append(url)
    return links


def _clean(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, parts.query, ""))


def section_prefixes(seeds: Iterable[str]) -> list[str]:
    """Paths a site-wide sitemap is narrowed to, when the outlet is a section.

    An outlet listed at a section of a bigger site (maine.gov/ifw) takes only
    that section's pages. A category page (/category/x) is not where articles
    live, and an outlet listed at a site's root takes everything, so either
    leaves the sitemap whole.
    """
    prefixes: list[str] = []
    for seed in seeds:
        path = urlsplit(seed).path.strip("/")
        last = path.rsplit("/", 1)[-1]
        if not path or path.startswith(("category/", "tag/")) or "." in last:
            return []
        prefixes.append(f"/{path}/")
    return prefixes


def pick_articles(
    entries: Iterable[Entry],
    since: dt.date,
    until: dt.date,
    *,
    skip: Iterable[str] = (),
    prefixes: Iterable[str] = (),
) -> list[Entry]:
    """The listed pages worth fetching for the period, newest first."""
    skipped = {_clean(url) for url in skip}
    prefixes = list(prefixes)
    seen: set[str] = set()
    dated: list[Entry] = []
    undated: list[Entry] = []
    for entry in entries:
        url = _clean(entry.url)
        path = urlsplit(url).path
        if url in seen or url in skipped or path in ("", "/") or NOT_PAGES.search(path):
            continue
        if prefixes and entry.source != "feed" and not path.startswith(tuple(prefixes)):
            continue
        seen.add(url)
        if entry.published is None:
            if entry.source == "feed":
                undated.append(entry)
        elif entry.published >= since and (entry.source == "lastmod" or entry.published <= until):
            dated.append(entry)
    dated.sort(key=lambda e: e.published or since, reverse=True)
    return (dated + undated[:MAX_UNDATED])[:MAX_ARTICLES]


# --- crawling ------------------------------------------------------------------------


class _Site:
    """One site, crawled one request at a time."""

    def __init__(
        self,
        client: Any,
        site: str,
        seeds: list[str],
        outlets: list[str],
        since: dt.date,
        until: dt.date,
    ) -> None:
        self.client = client
        self.seeds = seeds
        self.since = since
        self.until = until
        self.pause = settings.news_fetch_domain_delay_s
        self.report = SiteReport(site, "; ".join(outlets))
        # The host as the outlets' URLs give it, www or not.
        self.netloc = urlsplit(seeds[0]).netloc.lower()
        self.root = f"https://{self.netloc}"
        self._robots: dict[str, RobotFileParser | bool] = {}
        self._requests = 0
        self._stopped: str | None = None
        self._disallowed = 0

    async def _request(self, url: str) -> Any | None:
        if self._stopped:
            return None
        if self._requests:
            await asyncio.sleep(self.pause)
        self._requests += 1
        try:
            response = await self.client.get(url)
        except Exception as exc:
            log.info("sites.request_failed", url=url, error=str(exc)[:120])
            return None
        if response.status_code in STOP_STATUSES:
            self._stopped = f"{response.status_code} from {url}"
            return None
        return response if response.status_code < 400 else None

    async def _robots_for(self, url: str) -> RobotFileParser | bool:
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc.lower()}"
        if host in self._robots:
            return self._robots[host]
        if self._requests:
            await asyncio.sleep(self.pause)
        self._requests += 1
        rules: RobotFileParser | bool
        try:
            response = await self.client.get(f"{host}/robots.txt")
        except Exception as exc:
            log.info("sites.robots_unreachable", host=host, error=str(exc)[:120])
            rules = False
        else:
            if response.status_code in (401, 403):
                rules = False
                self._stopped = f"{response.status_code} on robots.txt"
            elif 400 <= response.status_code < 500:
                rules = True
            elif response.status_code >= 500:
                rules = False
            else:
                rules = RobotFileParser()
                rules.parse(response.text.splitlines())
        self._robots[host] = rules
        return rules

    async def get(self, url: str) -> Any | None:
        """A page, if robots.txt allows it and the site answers."""
        rules = await self._robots_for(url)
        if rules is False or (
            isinstance(rules, RobotFileParser) and not rules.can_fetch(settings.user_agent, url)
        ):
            self._disallowed += 1
            return None
        return await self._request(url)

    async def _start(self) -> list[str] | None:
        """Read robots.txt over HTTPS, else HTTP; the sitemaps it names, or None to stay out."""
        for scheme in ("https", "http"):
            rules = await self._robots_for(f"{scheme}://{self.netloc}/")
            if rules is not False:
                self.root = f"{scheme}://{self.netloc}"
                self.seeds = [urlunsplit((scheme, *urlsplit(seed)[1:4], "")) for seed in self.seeds]
                break
            if self._stopped:
                self.report.robots = "blocked"
                return None
        else:
            self.report.robots = "unreachable"
            return None
        if rules is True:
            self.report.robots = "none"
            return []
        assert isinstance(rules, RobotFileParser)
        self.report.robots = "ok"
        delay = rules.crawl_delay(settings.user_agent)
        if delay:
            self.pause = max(self.pause, float(delay))
            self.report.robots = f"ok, crawl-delay {delay}"
        return list(rules.site_maps() or [])

    async def _feeds(self) -> list[Entry]:
        found: list[str] = []
        for seed in self.seeds:
            response = await self.get(seed)
            if response is not None and "html" in response.headers.get("content-type", ""):
                found += [
                    url for url in feed_links(response.text, str(response.url)) if url not in found
                ]
        if not found:
            found = [urljoin(self.root, path) for path in FALLBACK_FEEDS]
        entries: list[Entry] = []
        for url in found[:MAX_FEEDS]:
            response = await self.get(url)
            if response is None:
                continue
            try:
                items = parse_feed(response.content, str(response.url))
            except ET.ParseError:
                continue
            if items:
                self.report.feeds.append(url)
                entries += items
        return entries

    async def _sitemaps(self, named: list[str]) -> list[Entry]:
        starts = named[:MAX_CHILD_SITEMAPS] or [urljoin(self.root, p) for p in FALLBACK_SITEMAPS]
        queue = [(url, 0) for url in starts]
        entries: list[Entry] = []
        while queue:
            url, depth = queue.pop(0)
            response = await self.get(url)
            if response is None:
                continue
            try:
                children, listed = parse_sitemap(response.content, str(response.url))
            except ET.ParseError:
                continue
            if listed:
                self.report.sitemaps.append(url)
                entries += listed
            if children and depth < 2:
                queue[:0] = [
                    (child, depth + 1) for child in pick_child_sitemaps(children, self.since)
                ]
            if entries and not named:
                break
        return entries

    async def run(self) -> list[dict[str, Any]]:
        report = self.report
        named = await self._start()
        if named is None:
            report.status = "blocked" if self._stopped else "unreachable"
            report.note = self._stopped or "no answer from the site"
            return []

        entries = await self._feeds()
        dated = [e.published for e in entries if e.published]
        # A feed lists only its latest items; one that is all in the period may
        # not reach back to its start.
        if not entries or (dated and min(dated) >= self.since):
            entries += await self._sitemaps(named)
        report.listed = len(entries)
        picked = pick_articles(
            entries,
            self.since,
            self.until,
            skip=[*self.seeds, self.root + "/"],
            prefixes=section_prefixes(self.seeds),
        )

        articles: list[dict[str, Any]] = []
        # A sitemap's lastmod is when a page last changed. A site that touches
        # every page daily lists its whole archive as new; give up on those
        # once a run of pages turns out to be older.
        older_in_a_row = 0
        for entry in picked:
            if entry.source == "lastmod" and older_in_a_row >= LASTMOD_GIVE_UP:
                continue
            response = await self.get(entry.url)
            if response is None or "html" not in response.headers.get("content-type", ""):
                continue
            report.fetched += 1
            article = await asyncio.to_thread(_article, response.text, str(response.url), entry)
            inside = article is not None and (
                self.since <= dt.date.fromisoformat(article["published"]) <= self.until
            )
            if entry.source == "lastmod":
                older_in_a_row = 0 if inside else older_in_a_row + 1
            if article and inside:
                article.update(
                    site=report.site, outlets=report.outlets, http_status=response.status_code
                )
                articles.append(article)
        report.kept = len(articles)
        if older_in_a_row >= LASTMOD_GIVE_UP:
            report.note = "sitemap dates are edit dates; stopped after older pages"

        if self._stopped:
            report.status = "blocked"
            report.note = f"stopped: {self._stopped}"
        elif not report.feeds and not report.sitemaps:
            report.status = "no_feed_or_sitemap"
        elif not picked:
            report.status = "nothing_in_period"
        if self._disallowed:
            report.note = (
                report.note + f"; {self._disallowed} URLs disallowed by robots.txt"
            ).lstrip("; ")
        return articles


def _article(html: str, url: str, entry: Entry) -> dict[str, Any] | None:
    """The article on a page, dated by its listing or else by the page itself."""
    import trafilatura

    with PARSE_LOCK:
        meta = trafilatura.extract_metadata(html, default_url=url)
    page_date = parse_date(meta.date) if meta and meta.date else None
    if entry.source in ("feed", "sitemap") and entry.published:
        published, basis = entry.published, entry.source
    elif page_date:
        published, basis = page_date, "page"
    else:
        # Only a lastmod, or nothing: when it was published is unknown.
        return None
    text = extract_text(html, url)
    return {
        "url": url,
        "title": entry.title or (meta.title if meta else None),
        "published": published.isoformat(),
        "date_from": basis,
        "author": meta.author if meta else None,
        "text_status": classify(text),
        "text_chars": len(text or ""),
        "fetched_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "text": text,
    }


async def scrape_sites(
    sites: dict[str, dict[str, list[str]]],
    since: dt.date,
    until: dt.date,
    *,
    on_site: Any = None,
) -> tuple[list[SiteReport], list[dict[str, Any]]]:
    """Crawl each site for articles published from ``since`` to ``until``.

    ``sites`` maps a host to its ``seeds`` (the outlets' listed URLs) and
    ``outlets`` (their names). ``on_site`` is called with each site's report
    and articles as it finishes, so a long run can be watched and kept.
    """
    import httpx2

    headers = {
        "User-Agent": settings.user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.8",
    }
    gate = asyncio.Semaphore(settings.news_fetch_concurrency)
    reports: list[SiteReport] = []
    articles: list[dict[str, Any]] = []

    async with httpx2.AsyncClient(
        headers=headers, follow_redirects=True, timeout=settings.news_fetch_timeout_s
    ) as client:

        async def one(site: str, info: dict[str, list[str]]) -> None:
            async with gate:
                crawler = _Site(client, site, info["seeds"], info["outlets"], since, until)
                try:
                    found = await crawler.run()
                except Exception as exc:  # One broken site must not end the run.
                    crawler.report.status = "failed"
                    crawler.report.note = str(exc)[:200]
                    found = []
                reports.append(crawler.report)
                articles.extend(found)
                if on_site is not None:
                    on_site(crawler.report, found)

        await asyncio.gather(*(one(site, info) for site, info in sites.items()))

    # A site that redirects to another on the list (an old domain) lists the
    # same articles twice; keep the first.
    seen: set[str] = set()
    unique = []
    for article in articles:
        if _clean(article["url"]) not in seen:
            seen.add(_clean(article["url"]))
            unique.append(article)
    return reports, unique


def sites_from_rows(rows: Iterable[dict[str, str]]) -> dict[str, dict[str, list[str]]]:
    """Group outlets by website host, www or not: the URLs they list and their names."""
    sites: dict[str, dict[str, list[str]]] = {}
    for row in rows:
        url = (row.get("website") or "").strip()
        if not url:
            continue
        if "//" not in url:
            url = f"https://{url}"
        host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        if not host:
            continue
        info = sites.setdefault(host, {"seeds": [], "outlets": []})
        if url not in info["seeds"]:
            info["seeds"].append(url)
        name = (row.get("outlet") or "").strip()
        if name and name not in info["outlets"]:
            info["outlets"].append(name)
    return sites
