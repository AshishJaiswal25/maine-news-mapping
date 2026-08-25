"""Anthropic server-side search and fetch tools.

These are declarations, not implementations - the tools run on Anthropic's
infrastructure and results arrive as content blocks in the same response. There
is nothing for us to execute, so no client-side handler exists.

Verified against langchain-anthropic 1.6: ``web_search_`` and ``web_fetch_`` are
recognized built-in prefixes, so passing these dicts to ``bind_tools`` routes
them through unchanged and any required beta header is added automatically.
"""

from __future__ import annotations

from typing import Any

# Bias results toward Maine. Search results for "town newsletter" are otherwise
# dominated by larger media markets, which is exactly the wrong direction for a
# project about small-town Maine.
MAINE_LOCATION: dict[str, Any] = {
    "type": "approximate",
    "country": "US",
    "region": "Maine",
    "timezone": "America/New_York",
}

# Domains that consume search budget without ever yielding a Maine information
# producer: business directories, aggregators, and social login walls.
BLOCKED_DOMAINS = [
    "yelp.com",
    "yellowpages.com",
    "manta.com",
    "bizapedia.com",
    "buzzfile.com",
    "pinterest.com",
    "tripadvisor.com",
]


def web_search_tool(max_uses: int = 8) -> dict[str, Any]:
    """Server-side web search, scoped to Maine.

    ``max_uses`` caps searches per turn. Kept modest by default: an unbounded
    search loop is one of the easier ways to burn a run's budget without
    improving recall.
    """
    return {
        "type": "web_search_20260209",
        "name": "web_search",
        "max_uses": max_uses,
        "user_location": MAINE_LOCATION,
        "blocked_domains": BLOCKED_DOMAINS,
    }


def web_fetch_tool(max_uses: int = 12, max_content_tokens: int = 30_000) -> dict[str, Any]:
    """Server-side page fetch.

    Only fetches URLs already present in the conversation, so it always follows
    a search rather than replacing it. Enrichment leans on this heavily: an
    outlet's About, Staff, and Advertise pages are where the real Layer A
    values live.

    ``max_content_tokens`` truncates very large pages. Set generously, because
    a masthead or staff list is often deep in a long page.

    Citations are deliberately *not* enabled. The API rejects citations combined
    with ``output_config.format``, which every extraction call in this project
    uses. The schemas require a verbatim ``excerpt`` per evidence item instead,
    which is the same guarantee by a different route.
    """
    return {
        "type": "web_fetch_20260209",
        "name": "web_fetch",
        "max_uses": max_uses,
        "max_content_tokens": max_content_tokens,
    }


def discovery_tools() -> list[dict[str, Any]]:
    """Search-heavy toolset: casting a wide net over many candidate sources."""
    return [web_search_tool(max_uses=10), web_fetch_tool(max_uses=8)]


def enrichment_tools() -> list[dict[str, Any]]:
    """Fetch-heavy toolset: reading one known outlet's own pages closely."""
    return [web_search_tool(max_uses=4), web_fetch_tool(max_uses=14)]
