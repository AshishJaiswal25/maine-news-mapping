"""Resolve free-text Maine town names to county-subdivision GEOIDs.

Layer A stores what an outlet's own pages claim: "we cover Machias and
Eastport". Every map needs those strings to become GEOIDs, and this is where
that happens.

The module refuses to guess. Maine contains four subdivisions whose bare names
are not unique, and one pair - Rangeley town and Rangeley plantation - sits in
the same county, so even a county qualifier cannot separate them. Returning the
wrong one of a pair is worse than returning nothing, because a wrong GEOID
silently attributes coverage to a town that does not have it.

Ambiguity is derived from the boundary set rather than hardcoded, so it stays
correct across TIGER vintages.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

from src.geo.schemas import Municipality, NameMatch
from src.utils.logger import get_logger
from src.vocab import MuniType

log = get_logger(__name__)

# Maine county FIPS to name. Used to interpret a qualified name such as
# "Lincoln, Penobscot County", which is the only way to separate Lincoln town
# from Lincoln plantation.
MAINE_COUNTIES: dict[str, str] = {
    "001": "Androscoggin",
    "003": "Aroostook",
    "005": "Cumberland",
    "007": "Franklin",
    "009": "Hancock",
    "011": "Kennebec",
    "013": "Knox",
    "015": "Lincoln",
    "017": "Oxford",
    "019": "Penobscot",
    "021": "Piscataquis",
    "023": "Sagadahoc",
    "025": "Somerset",
    "027": "Waldo",
    "029": "Washington",
    "031": "York",
}

COUNTY_NAME_TO_FIPS: dict[str, str] = {name.lower(): fips for fips, name in MAINE_COUNTIES.items()}

# Trailing words describing the municipal form, stripped during normalization so
# "Brunswick town", "Brunswick", and "Town of Brunswick" all match.
#
# The word is stripped from the lookup key but not discarded: for Rangeley it is
# the only thing that separates the town from the plantation, since both sit in
# Franklin County. :func:`form_hint` recovers it as a municipal-form hint.
FORM_WORD_TO_MUNI_TYPE: dict[str, MuniType | None] = {
    "town": MuniType.TOWN,
    "city": MuniType.CITY,
    "plantation": MuniType.PLANTATION,
    "township": MuniType.TOWNSHIP,
    "twp": MuniType.TOWNSHIP,
    "ut": MuniType.UNORGANIZED,
    "gore": MuniType.GORE,
    "reservation": MuniType.RESERVATION,
    # Not a Maine county-subdivision form; strip it but infer nothing.
    "village": None,
}

FORM_WORDS = frozenset(FORM_WORD_TO_MUNI_TYPE)


def display_names(municipalities: list[Municipality]) -> dict[str, str]:
    """GEOID -> the name to show a reader: "Portland", not "Portland city".

    The municipal form is kept only where two subdivisions share a bare name,
    so "Lincoln town" and "Lincoln plantation" stay tell-apart. Exports and
    the gazetteer keep the full Census names.
    """
    counts: dict[str, int] = defaultdict(int)
    for m in municipalities:
        counts[m.name] += 1
    return {m.geoid: m.full_name if counts[m.name] > 1 else m.name for m in municipalities}


def form_hint(name: str) -> MuniType | None:
    """Recover the municipal form named in ``name``, if any.

    "Rangeley plantation" yields ``PLANTATION``; "Rangeley" yields ``None``.
    """
    text = _PUNCTUATION.sub(" ", name.casefold())
    words = _WHITESPACE.sub(" ", text).strip().split()
    if not words:
        return None
    if len(words) > 2 and words[0] in FORM_WORDS and words[1] == "of":
        return FORM_WORD_TO_MUNI_TYPE.get(words[0])
    if len(words) > 1 and words[-1] in FORM_WORDS:
        return FORM_WORD_TO_MUNI_TYPE.get(words[-1])
    return None


# Maine town names that are also well-known places elsewhere in the world.
# These are NOT ambiguous within this gazetteer - each resolves to exactly one
# Maine subdivision. They are recorded because they are a hazard for the
# corpus-based coverage measurement: an article containing "China" is almost
# certainly about the country, not the town in Kennebec County.
#
# This is the list named in the project's own status update, not an exhaustive
# one. Extending it is a domain-review task alongside the beat taxonomy, since
# names like "Industry", "Union", and "Liberty" are common English words and
# carry the same hazard for different reasons.
NONLOCAL_HOMONYMS = frozenset(
    {
        "belfast",
        "china",
        "denmark",
        "lisbon",
        "mexico",
        "naples",
        "norway",
        "paris",
        "peru",
        "poland",
        "rome",
        "sweden",
    }
)

_STATE_QUALIFIERS = frozenset({"me", "maine"})
_PUNCTUATION = re.compile(r"[^\w\s]")
_WHITESPACE = re.compile(r"\s+")


def normalize(name: str) -> str:
    """Reduce a town name to a comparable key.

    Handles the four variations that actually occur in Maine source text:
    accents, the "St." / "Saint" split, the hyphen in Dover-Foxcroft, and a
    trailing or leading form word.
    """
    text = unicodedata.normalize("NFKD", name)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.casefold()

    # "Saint Agatha" and "St. Agatha" must collide, while "Stacyville" must not
    # be touched, so the space is part of the pattern.
    text = re.sub(r"^saint\s+", "st ", text)
    text = re.sub(r"^st\.\s*", "st ", text)

    text = _PUNCTUATION.sub(" ", text)
    text = _WHITESPACE.sub(" ", text).strip()

    words = text.split()
    # "Town of Brunswick"
    if len(words) > 2 and words[0] in FORM_WORDS and words[1] == "of":
        words = words[2:]
    # "Brunswick town"
    while len(words) > 1 and words[-1] in FORM_WORDS:
        words = words[:-1]

    return " ".join(words)


def _split_qualifiers(raw: str) -> tuple[str, str | None]:
    """Separate a name from a trailing county or state qualifier.

    Accepts "Lincoln, Penobscot County", "Lincoln (Penobscot)", "Lincoln, ME",
    and combinations. Returns the bare name and a county FIPS when one was
    given and recognized.
    """
    text = raw.strip()
    county_fips: str | None = None

    # "Lincoln (Penobscot)" -> "Lincoln, Penobscot"
    text = re.sub(r"\s*\(([^)]*)\)\s*$", r", \1", text)

    parts = [part.strip() for part in text.split(",") if part.strip()]
    if not parts:
        return "", None

    name = parts[0]
    for part in parts[1:]:
        cleaned = re.sub(r"\bcounty\b", "", part, flags=re.IGNORECASE).strip()
        key = cleaned.casefold()
        if key in _STATE_QUALIFIERS:
            continue
        if key in COUNTY_NAME_TO_FIPS:
            county_fips = COUNTY_NAME_TO_FIPS[key]

    return name, county_fips


class Gazetteer:
    """Name-to-GEOID index over a set of municipalities.

    Built once from the ingested boundary set and then queried. Construction is
    cheap enough that it is not worth caching across processes.
    """

    def __init__(self, municipalities: list[Municipality]) -> None:
        self._by_geoid: dict[str, Municipality] = {m.geoid: m for m in municipalities}

        # Indexed on the bare name only. Indexing the full name as well would be
        # pointless: normalization strips the form word, so "Rangeley
        # plantation" and "Rangeley" always collapse to the same key. The form
        # word is recovered separately, as a hint - see :func:`form_hint`.
        self._by_normalized: dict[str, list[Municipality]] = defaultdict(list)
        for municipality in municipalities:
            self._by_normalized[normalize(municipality.name)].append(municipality)

        self._ambiguous = frozenset(
            key
            for key, matches in self._by_normalized.items()
            if len({m.geoid for m in matches}) > 1
        )

        log.info(
            "gazetteer.built",
            municipalities=len(self._by_geoid),
            keys=len(self._by_normalized),
            ambiguous=len(self._ambiguous),
        )

    def __len__(self) -> int:
        return len(self._by_geoid)

    @property
    def ambiguous_keys(self) -> frozenset[str]:
        """Normalized names that map to more than one subdivision."""
        return self._ambiguous

    def get(self, geoid: str) -> Municipality | None:
        return self._by_geoid.get(geoid)

    def resolve(
        self,
        name: str,
        *,
        county_fips: str | None = None,
        muni_type: MuniType | None = None,
    ) -> NameMatch:
        """Resolve one name to a single subdivision.

        ``county_fips`` and ``muni_type`` narrow an otherwise ambiguous name.
        A qualifier embedded in the string, such as "Lincoln, Penobscot County",
        is honored and overrides nothing - it is used only when the caller did
        not pass an explicit hint.
        """
        raw = (name or "").strip()
        if not raw:
            return NameMatch(query=name, outcome="not_found", note="empty name")

        bare, embedded_county = _split_qualifiers(raw)
        effective_county = county_fips or embedded_county
        effective_type = muni_type or form_hint(bare)
        key = normalize(bare)

        if not key:
            return NameMatch(
                query=name, outcome="not_found", note="name reduced to nothing after normalization"
            )

        matches = self._by_normalized.get(key, [])
        if not matches:
            return NameMatch(
                query=name,
                outcome="not_found",
                note=f"no Maine county subdivision matches {bare!r}",
            )

        # Deduplicate: a subdivision can be indexed under both its bare and
        # full name, and both may normalize into this bucket.
        unique = {m.geoid: m for m in matches}
        narrowed = list(unique.values())

        if len(narrowed) > 1 and effective_county:
            narrowed = [m for m in narrowed if m.county_fips == effective_county] or narrowed
        if len(narrowed) > 1 and effective_type:
            narrowed = [m for m in narrowed if m.muni_type == effective_type] or narrowed

        if len(narrowed) == 1:
            match = narrowed[0]
            exact = bare.strip() == match.name or bare.strip() == match.full_name
            return NameMatch(
                query=name,
                geoid=match.geoid,
                resolved_name=match.full_name,
                outcome="exact" if exact else "normalized",
            )

        options = sorted(
            f"{m.full_name} ({MAINE_COUNTIES.get(m.county_fips, m.county_fips)} County, {m.geoid})"
            for m in narrowed
        )
        return NameMatch(
            query=name,
            outcome="ambiguous",
            candidates=[m.geoid for m in sorted(narrowed, key=lambda m: m.geoid)],
            note=(
                f"{bare!r} matches {len(narrowed)} subdivisions: {'; '.join(options)}. "
                "Qualify it with a county or a municipal form."
            ),
        )

    def resolve_many(self, names: list[str]) -> list[NameMatch]:
        """Resolve a list of names, preserving order."""
        return [self.resolve(name) for name in names]

    def is_nonlocal_homonym(self, name: str) -> bool:
        """Whether this name is also a well-known place outside Maine.

        Relevant to counting place mentions in article text, not to resolving a
        coverage claim. See :data:`NONLOCAL_HOMONYMS`.
        """
        return normalize(name) in NONLOCAL_HOMONYMS
