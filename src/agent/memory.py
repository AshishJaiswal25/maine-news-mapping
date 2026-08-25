"""Dedupe memory across sweeps and runs.

The brief's hardest data-quality problem at Layer A is that one outlet shows up
under several identities: a legal entity, a masthead, a domain, and a Facebook
page. Exact-key matching catches the easy repeats; this module adds the cheap
fuzzy layer that catches the rest without pulling in embeddings.

Two mechanisms:

* **Exact key** - registrable domain, or slugified name for platform-hosted
  outlets. Fast and unambiguous when it fires.
* **Normalized name** - strips leading articles, common media suffixes, and
  punctuation so "The Ellsworth American" and "Ellsworth American Inc." collide.

Anything this misses reaches human review, which is the intended backstop. The
cost of a false merge (two real outlets recorded as one, permanently hiding
one of them) is much higher than the cost of a duplicate a reviewer rejects, so
the matching here is deliberately conservative.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from src.agent.schemas import DiscoveredOutlet, normalize_host, slugify
from src.utils.logger import get_logger

log = get_logger(__name__)

# Leading articles, dropped before comparison.
_LEADING_ARTICLE = re.compile(r"^(the|a|an)\s+", re.IGNORECASE)
# Corporate and media suffixes that carry no identifying information.
_NOISE_WORDS = re.compile(
    r"\b("
    r"inc|incorporated|llc|llp|ltd|corp|corporation|co|company|"
    r"news|newspaper|newspapers|media|group|publishing|publishers|publications|"
    r"online|digital|dot\s*com|press"
    r")\b",
    re.IGNORECASE,
)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def normalize_name(name: str) -> str:
    """Reduce an outlet name to a comparable core.

    "The Ellsworth American, Inc." and "Ellsworth American Newspaper" both
    reduce to "ellsworth american".
    """
    value = _LEADING_ARTICLE.sub("", name.strip())
    value = _NOISE_WORDS.sub(" ", value)
    value = _NON_ALNUM.sub(" ", value.lower())
    return " ".join(value.split())


class DedupeIndex:
    """Membership test over everything already known or staged."""

    def __init__(self, known_keys: Iterable[str] = ()) -> None:
        self._keys: set[str] = set()
        self._names: dict[str, str] = {}
        for key in known_keys:
            self._keys.add(key)
            # A key may be a domain or a slug; index the slug form as a name so
            # slug-keyed entries still participate in fuzzy matching.
            if "." not in key:
                self._names.setdefault(normalize_name(key.replace("-", " ")), key)

    def __len__(self) -> int:
        return len(self._keys)

    def __contains__(self, key: str) -> bool:
        return key in self._keys

    @property
    def keys(self) -> set[str]:
        """Every identity key currently indexed."""
        return set(self._keys)

    def register(self, name: str, key: str) -> None:
        """Record an identity so later candidates collide with it."""
        self._keys.add(key)
        normalized = normalize_name(name)
        if normalized:
            self._names.setdefault(normalized, key)

    def duplicate_of(self, candidate: DiscoveredOutlet) -> str | None:
        """Return the existing key this candidate duplicates, or None.

        Checks exact key first, then normalized name. A name match is only
        trusted when the normalized form is long enough to be distinctive -
        short forms like "wabi" or "sun" collide across unrelated outlets.
        """
        key = candidate.dedupe_key
        if key in self._keys:
            return key

        normalized = normalize_name(candidate.name)
        if len(normalized) >= 8 and normalized in self._names:
            existing = self._names[normalized]
            # A different domain with the same normalized name is a likely but
            # not certain duplicate: sister papers in a chain often share a
            # naming pattern. Log it so a reviewer can see why it was dropped.
            log.info(
                "dedupe.name_match",
                candidate=candidate.name,
                normalized=normalized,
                existing_key=existing,
                candidate_key=key,
            )
            return existing

        return None

    def filter_new(
        self, candidates: Iterable[DiscoveredOutlet]
    ) -> tuple[list[DiscoveredOutlet], list[tuple[DiscoveredOutlet, str]]]:
        """Split candidates into (new, duplicates_with_matched_key).

        Registers each new candidate as it passes, so two spellings of the same
        outlet inside a single sweep collide with each other rather than both
        surviving.
        """
        fresh: list[DiscoveredOutlet] = []
        duplicates: list[tuple[DiscoveredOutlet, str]] = []

        for candidate in candidates:
            existing = self.duplicate_of(candidate)
            if existing is not None:
                duplicates.append((candidate, existing))
                continue
            fresh.append(candidate)
            self.register(candidate.name, candidate.dedupe_key)

        return fresh, duplicates


def candidate_identity(name: str, website_url: str | None) -> str:
    """Identity key for a name/URL pair, matching ``DiscoveredOutlet.dedupe_key``.

    Exposed for callers that hold loose values rather than a model instance,
    such as the MCP server's review tools.
    """
    from src.agent.schemas import PLATFORM_HOSTS

    host = normalize_host(website_url)
    if host and host not in PLATFORM_HOSTS:
        return host
    return slugify(name)
