"""Merge copies of one story into a group.

Maine syndicates heavily. Masthead Maine's papers (the Press Herald, Sun
Journal, Kennebec Journal, Morning Sentinel) share a newsroom's output, wire
stories run everywhere, and an updated story can reappear under a new id. Left
alone, one event becomes four map counts and four paid geotag calls.

Merging rather than dropping is deliberate: a group remembers every outlet that
ran the story. The "written about" view counts the group once; the "published
from" view counts each outlet that published it, which is what that view means.

Three signals, from strongest to weakest, each a union-find edge:

``url``    the same normalized URL (tracking parameters and ``www.`` removed).
``title``  the same normalized headline, or headlines whose word sets nearly
           coincide, published within a few days of each other. Very short
           headlines ("Obituaries", "Police log") are excluded: they repeat
           daily and are different stories every time.
``text``   article bodies whose five-word shingles overlap heavily. This is the
           one that catches syndicated copies given a new headline, and it only
           runs on text that extracted cleanly - two identical paywall stubs
           are not the same story.

Pure functions over plain dicts, so the rules are testable without a database.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import date, datetime
from itertools import combinations
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Headlines this short repeat as different stories (daily columns, logs).
MIN_TITLE_TOKENS = 4
# Near-identical headlines: word-set Jaccard at or above this, and long enough
# that a coincidence is implausible.
NEAR_TITLE_JACCARD = 0.85
NEAR_TITLE_MIN_TOKENS = 6
TITLE_WINDOW_DAYS = 3
# One outlet using one headline on this many different URLs is not a story but
# a placeholder - Media Cloud records some sites' name ("The Lincoln County
# News") as the title of every page. Such headlines are never merge evidence.
PLACEHOLDER_TITLE_URLS = 3

SHINGLE_WORDS = 5
TEXT_JACCARD = 0.6
TEXT_WINDOW_DAYS = 4
# Shingles sampled for candidate generation (1 in N), and shingles too common
# to be evidence (boilerplate: newsletter pitches, "Copyright ...").
SAMPLE_MODULUS = 8
MAX_SHINGLE_DOC_FREQ = 25

_TRACKING_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "cmpid", "ref", "rss")
_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "the",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "by",
        "with",
        "is",
        "are",
        "was",
        "be",
        "as",
        "it",
        "its",
        "this",
        "that",
        "after",
        "over",
        "new",
        "says",
        "say",
    }
)

REASON_RANK = {"url": 0, "title": 1, "text": 2}


def url_key(url: str) -> str:
    """A URL with the parts that vary between copies of one page removed."""
    parts = urlsplit((url or "").strip())
    host = parts.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=False)
        if not key.lower().startswith(_TRACKING_PREFIXES)
    ]
    path = re.sub(r"/+$", "", parts.path) or "/"
    return urlunsplit(("", host, path, urlencode(sorted(query)), ""))


def title_key(title: str) -> str:
    """A headline reduced to lowercase words, outlet suffix removed.

    Only a ``" | Outlet"`` suffix is stripped. A trailing ``" - ..."`` is too
    often part of the headline itself to remove safely.
    """
    text = (title or "").split(" | ")[0].lower()
    return " ".join(_WORD.findall(text))


def title_tokens(key: str) -> frozenset[str]:
    return frozenset(word for word in key.split() if word not in _STOPWORDS)


def shingles(text: str, size: int = SHINGLE_WORDS) -> frozenset[int]:
    words = _WORD.findall((text or "").lower())
    if len(words) < size:
        return frozenset()
    return frozenset(
        int.from_bytes(
            hashlib.blake2b(" ".join(words[i : i + size]).encode(), digest_size=8).digest()
        )
        for i in range(len(words) - size + 1)
    )


def jaccard(a: frozenset[Any], b: frozenset[Any]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _day(value: str) -> float:
    """A published date as fractional days, for window comparisons."""
    text = (value or "").replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        try:
            moment = datetime.combine(date.fromisoformat(text[:10]), datetime.min.time())
        except ValueError:
            return 0.0
    return moment.timestamp() / 86400


class _UnionFind:
    def __init__(self, items: list[str]) -> None:
        self.parent = {item: item for item in items}

    def find(self, item: str) -> str:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a: str, b: str) -> None:
        root_a, root_b = self.find(a), self.find(b)
        if root_a != root_b:
            self.parent[root_b] = root_a


def group_stories(
    stories: list[dict[str, Any]],
    texts: dict[str, dict[str, Any]] | None = None,
) -> list[tuple[str, str, str]]:
    """Group stories; return ``(story_id, group_id, reason)`` for every story.

    ``group_id`` is the canonical member's story id. The canonical member is
    the copy with the most cleanly extracted text, then the earliest published,
    because that is the copy the geotagger should read.
    """
    texts = texts or {}
    ids = [story["id"] for story in stories]
    by_id = {story["id"]: story for story in stories}
    day = {sid: _day(by_id[sid]["published_at"]) for sid in ids}
    uf = _UnionFind(ids)
    # The strongest reason a story was joined to anything.
    reason: dict[str, str] = {}

    def join(a: str, b: str, why: str) -> None:
        uf.union(a, b)
        for sid in (a, b):
            if sid not in reason or REASON_RANK[why] < REASON_RANK[reason[sid]]:
                reason[sid] = why

    # 1. Same URL.
    by_url: dict[str, list[str]] = defaultdict(list)
    for sid in ids:
        by_url[by_url_key(by_id[sid])].append(sid)
    for members in by_url.values():
        for other in members[1:]:
            join(members[0], other, "url")

    # 2. Same or near-identical headline, within the window.
    keys = {sid: title_key(by_id[sid]["title"]) for sid in ids}
    urls_per_title: dict[tuple[str, str], set[str]] = defaultdict(set)
    for sid in ids:
        urls_per_title[(by_id[sid]["domain"], keys[sid])].add(by_url_key(by_id[sid]))
    placeholder = {
        sid
        for sid in ids
        if len(urls_per_title[(by_id[sid]["domain"], keys[sid])]) >= PLACEHOLDER_TITLE_URLS
    }
    tokens = {sid: frozenset() if sid in placeholder else title_tokens(keys[sid]) for sid in ids}
    by_title: dict[str, list[str]] = defaultdict(list)
    for sid in ids:
        if sid not in placeholder and len(keys[sid].split()) >= MIN_TITLE_TOKENS:
            by_title[keys[sid]].append(sid)
    for members in by_title.values():
        for a, b in combinations(members, 2):
            if abs(day[a] - day[b]) <= TITLE_WINDOW_DAYS:
                join(a, b, "title")

    token_index: dict[str, list[str]] = defaultdict(list)
    for sid in ids:
        if len(tokens[sid]) >= NEAR_TITLE_MIN_TOKENS:
            for token in tokens[sid]:
                token_index[token].append(sid)
    shared: dict[tuple[str, str], int] = defaultdict(int)
    for members in token_index.values():
        if len(members) > 200:  # a word in hundreds of headlines is not evidence
            continue
        for a, b in combinations(sorted(members), 2):
            shared[(a, b)] += 1
    for (a, b), overlap in shared.items():
        if overlap < NEAR_TITLE_MIN_TOKENS - 1 or abs(day[a] - day[b]) > TITLE_WINDOW_DAYS:
            continue
        if jaccard(tokens[a], tokens[b]) >= NEAR_TITLE_JACCARD:
            join(a, b, "title")

    # 3. Near-identical article bodies, on cleanly extracted text only.
    sets = {
        sid: shingles(texts[sid]["text"])
        for sid in ids
        if texts.get(sid, {}).get("status") in ("ok",) and texts[sid].get("text")
    }
    sample_index: dict[int, list[str]] = defaultdict(list)
    for sid, values in sets.items():
        for value in values:
            if value % SAMPLE_MODULUS == 0:
                sample_index[value].append(sid)
    candidates: dict[tuple[str, str], int] = defaultdict(int)
    for members in sample_index.values():
        if len(members) > MAX_SHINGLE_DOC_FREQ:
            continue
        for a, b in combinations(sorted(members), 2):
            candidates[(a, b)] += 1
    for (a, b), overlap in candidates.items():
        if overlap < 2 or abs(day[a] - day[b]) > TEXT_WINDOW_DAYS:
            continue
        if jaccard(sets[a], sets[b]) >= TEXT_JACCARD:
            join(a, b, "text")

    # Canonical member per group.
    members_of: dict[str, list[str]] = defaultdict(list)
    for sid in ids:
        members_of[uf.find(sid)].append(sid)

    def preference(sid: str) -> tuple[int, int, float, str]:
        text = texts.get(sid, {})
        clean = 0 if text.get("status") == "ok" else 1
        return (clean, -int(text.get("chars") or 0), day[sid], sid)

    rows: list[tuple[str, str, str]] = []
    for members in members_of.values():
        canonical = min(members, key=preference)
        for sid in members:
            why = "canonical" if sid == canonical else reason.get(sid, "title")
            rows.append((sid, canonical, why))
    return rows


def by_url_key(story: dict[str, Any]) -> str:
    return story.get("url_key") or url_key(story.get("url", ""))
