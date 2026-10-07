"""The closed set of fetch operations.

No query language is generated anywhere. Each function below is a fixed fetch
over the read model, and the language model's only job is choosing which one to
call and with what arguments. That keeps every answer reproducible from a
recorded (fetch name, arguments) pair, and it makes the failure surface small:
a wrong tool choice is visible in the audit trail, whereas a subtly wrong
generated query is not.

Every function returns ``(rows, note)``. A non-empty ``note`` means the fetch
could not be completed as asked, and says why. Returning an empty list with no
note would let "nothing matched" and "this cannot be computed" collapse into
the same answer, which is the failure mode this whole layer exists to prevent.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from src.query.store import QueryStore
from src.utils.logger import get_logger
from src.vocab import CoverageType, Medium, OutletStatus, OwnershipType

log = get_logger(__name__)

Rows = list[dict[str, Any]]
FetchResult = tuple[Rows, str | None]

# Cap on rows returned to the model. The registry is small now, but an
# unbounded fetch would eventually blow the context window mid-answer.
MAX_ROWS = 200


def _entry_row(entry: Any) -> dict[str, Any]:
    """Flatten a registry entry for return to the model."""
    return {
        "name": entry.name,
        "medium": entry.medium.value,
        "status": entry.status.value,
        "website_url": entry.website_url,
        "ownership_name": entry.ownership_name,
        "ownership_type": entry.ownership_type.value,
        "funding_models": list(entry.funding_models),
        "topics": list(entry.primary_topics),
        "towns_covered": [
            {"town": claim.municipality_name, "coverage": claim.coverage_type.value}
            for claim in entry.coverage
        ],
        "record_complete": entry.enriched,
    }


def survey_status(store: QueryStore) -> FetchResult:
    """What has been surveyed so far, and when.

    The right first call for any question about absence.
    """
    coverage = store.survey_coverage()
    rows = [
        {
            "scope": record.scope,
            "surveyed_at": record.surveyed_at.isoformat(),
            "candidates_found": record.candidates_found,
            "status": record.status,
        }
        for record in coverage.surveys
    ]
    note = None if rows else "No collection run has completed, so nothing has been surveyed."
    return rows, note


def registry_summary(store: QueryStore) -> FetchResult:
    """Counts of approved outlets by medium and status."""
    entries = store.registry()
    if not entries:
        return [], "The registry is empty - no outlet has been approved yet."

    by_medium = Counter(entry.medium.value for entry in entries)
    by_status = Counter(entry.status.value for entry in entries)
    incomplete = sum(1 for entry in entries if not entry.enriched)

    rows: Rows = [{"dimension": "total", "key": "outlets", "count": len(entries)}]
    rows += [{"dimension": "medium", "key": k, "count": v} for k, v in by_medium.most_common()]
    rows += [{"dimension": "status", "key": k, "count": v} for k, v in by_status.most_common()]
    if incomplete:
        rows.append({"dimension": "data_quality", "key": "record_incomplete", "count": incomplete})
    return rows, None


def find_outlets(
    store: QueryStore,
    *,
    name_contains: str | None = None,
    medium: str | None = None,
    status: str | None = None,
    ownership_type: str | None = None,
    funding_model: str | None = None,
) -> FetchResult:
    """Approved outlets matching the given filters.

    Unrecognized filter values are reported rather than silently ignored -
    quietly dropping a filter would return a broader set than was asked for and
    present it as the answer.
    """
    entries = store.registry()
    if not entries:
        return [], "The registry is empty - no outlet has been approved yet."

    for value, enum_cls, label in (
        (medium, Medium, "medium"),
        (status, OutletStatus, "status"),
        (ownership_type, OwnershipType, "ownership_type"),
    ):
        if value is not None and value not in {member.value for member in enum_cls}:
            allowed = ", ".join(sorted(m.value for m in enum_cls))
            return [], f"{label} must be one of: {allowed}. Got {value!r}."

    matched = entries
    if name_contains:
        needle = name_contains.strip().casefold()
        matched = [e for e in matched if needle in e.name.casefold()]
    if medium:
        matched = [e for e in matched if e.medium.value == medium]
    if status:
        matched = [e for e in matched if e.status.value == status]
    if ownership_type:
        matched = [e for e in matched if e.ownership_type.value == ownership_type]
    if funding_model:
        matched = [e for e in matched if funding_model in e.funding_models]

    rows = [_entry_row(entry) for entry in matched[:MAX_ROWS]]
    note = None
    if len(matched) > MAX_ROWS:
        note = f"Showing {MAX_ROWS} of {len(matched)} matches."
    elif not matched:
        note = "No approved outlet matches those filters."
    return rows, note


def coverage_for_town(store: QueryStore, municipality: str) -> FetchResult:
    """Which outlets cover a named town, and how closely.

    The note distinguishes the two cases that must never be conflated: no
    outlet covers this town, versus this town falls outside every scope we
    have surveyed.
    """
    town = municipality.strip()
    if not town:
        return [], "No municipality name was given."

    entries = store.registry()
    coverage = store.survey_coverage()

    matched = [entry for entry in entries if entry.covers(town)]
    rows: Rows = []
    for entry in matched:
        for claim in entry.coverage:
            if claim.municipality_name.strip().casefold() == town.casefold():
                rows.append(
                    {
                        "outlet": entry.name,
                        "medium": entry.medium.value,
                        "coverage": claim.coverage_type.value,
                        "confidence": claim.confidence,
                        "reasoning": claim.reasoning,
                        "website_url": entry.website_url,
                        "ownership_name": entry.ownership_name,
                    }
                )

    if rows:
        return rows, None

    if coverage.is_empty:
        return [], (
            f"No outlet on record covers {town}, but nothing has been surveyed yet, "
            "so this says nothing about whether coverage exists."
        )
    return [], (
        f"No outlet on record covers {town}. Surveyed scopes so far: "
        f"{', '.join(coverage.scopes) or 'none'}. If {town} falls outside those, "
        "this is a gap in our collection rather than a finding about coverage."
    )


def towns_covered_by(store: QueryStore, outlet_name: str) -> FetchResult:
    """Which towns a named outlet covers."""
    needle = outlet_name.strip().casefold()
    if not needle:
        return [], "No outlet name was given."

    matches = [entry for entry in store.registry() if needle in entry.name.casefold()]
    if not matches:
        return [], f"No approved outlet matches {outlet_name!r}."

    rows = [
        {
            "outlet": entry.name,
            "town": claim.municipality_name,
            "coverage": claim.coverage_type.value,
            "confidence": claim.confidence,
        }
        for entry in matches
        for claim in entry.coverage
    ]
    if not rows:
        return [], (
            f"{matches[0].name} is in the registry but has no coverage claims recorded, "
            "which usually means its record was approved before enrichment ran."
        )
    return rows, None


def ownership_concentration(store: QueryStore) -> FetchResult:
    """Outlet counts per owner, for the ownership-concentration analysis.

    Owners named ``unknown:*`` are outlets whose ownership was never
    established. They are reported separately rather than pooled, because
    pooling them would invent a fictitious large owner.
    """
    entries = [entry for entry in store.registry() if entry.enriched]
    if not entries:
        return [], "No enriched outlet records exist yet, so ownership cannot be analysed."

    counts = Counter(entry.owner_key for entry in entries)
    known = {k: v for k, v in counts.items() if not k.startswith("unknown:")}
    unknown_count = sum(v for k, v in counts.items() if k.startswith("unknown:"))

    rows: Rows = [
        {
            "owner": owner,
            "outlets": count,
            "share_of_known": round(count / sum(known.values()), 3) if known else None,
        }
        for owner, count in sorted(known.items(), key=lambda kv: -kv[1])
    ]
    if unknown_count:
        rows.append(
            {
                "owner": "(ownership not established)",
                "outlets": unknown_count,
                "share_of_known": None,
            }
        )

    note = None
    if not known:
        note = "Ownership was not established for any outlet, so concentration cannot be computed."
    elif unknown_count:
        note = (
            f"{unknown_count} outlet(s) have no ownership on record and are excluded "
            "from the shares shown."
        )
    return rows, note


def news_deserts(store: QueryStore, min_population: int = 0) -> FetchResult:
    """Towns with no primary coverage.

    Cannot be answered yet, and says so. Identifying towns with *no* coverage
    requires the full list of roughly 490 Maine municipalities; all we currently
    hold is the set of towns some outlet already mentions. Filtering that set
    would return towns that are covered and call them deserts, while omitting
    every genuinely uncovered town - an answer that is not merely incomplete but
    inverted.
    """
    if not store.has_municipal_boundaries():
        return [], (
            "This cannot be answered yet. Identifying towns with no coverage requires "
            "the full list of Maine municipalities, which has not been loaded. Run "
            "`python main.py geo fetch` to ingest TIGER county subdivision boundaries."
        )

    entries = store.registry()
    uncovered = [
        town
        for town in store.known_municipalities()
        if not any(entry.covers(town, kinds=[CoverageType.PRIMARY]) for entry in entries)
    ]
    rows = [{"town": town} for town in uncovered]

    # Reported rather than silently applied. Population needs an ACS ingestion
    # that does not exist, and quietly ignoring the filter would return every
    # small town while presenting the list as though it had been filtered.
    note = None
    if min_population > 0:
        note = (
            f"Population data is not loaded, so the min_population={min_population} filter "
            "was NOT applied - every municipality is listed regardless of size. Ingesting "
            "American Community Survey population would make this filter work."
        )
    elif not rows:
        note = "Every known municipality has at least one outlet with primary coverage."

    return rows, note


def compare_needs_to_supply(store: QueryStore, indicator: str) -> FetchResult:
    """The Needs vs Supply overlay. Not yet possible.

    Requires two things we do not have: a fixed beat taxonomy so coverage is
    countable, and the Census and health indicator layers to join against.
    """
    return [], (
        f"Comparing {indicator!r} against news supply is not possible yet. It needs a "
        "fixed beat taxonomy (topics are currently free text and cannot be counted) "
        "and the Census and public-health layers, neither of which is loaded."
    )


# --- Media Cloud -------------------------------------------------------------
# These three read a live third-party archive rather than our registry. Their
# notes say so on every call, without exception. A mention count from an
# external index and a reviewed coverage claim are different kinds of evidence,
# and an answer that blurs them is worse than one that admits to having neither.

_MEDIACLOUD_CAVEAT = (
    "Source: Media Cloud, an external news archive covering 68 catalogued Maine "
    "outlets. This is NOT our reviewed registry. Media Cloud indexes larger "
    "outlets thoroughly and may not index small weeklies at all, so a low count "
    "is not evidence of low coverage."
)

_RATE_LIMIT_NOTE = (
    "Media Cloud allows two requests per minute and that limit was reached. "
    "Wait a moment and ask again."
)


def _mediacloud_guard() -> str | None:
    """Why Media Cloud cannot be queried, or None if it can."""
    from src.sources import mediacloud

    if not mediacloud.is_configured():
        return (
            "Media Cloud is not configured. Register free at "
            "https://search.mediacloud.org/ and set MNEM_MEDIACLOUD_API_KEY."
        )
    return None


def search_maine_news(store: QueryStore, query: str, days: int = 180) -> FetchResult:
    """Recent published stories from Maine outlets matching a search term."""
    from src.sources import mediacloud

    if (blocked := _mediacloud_guard()) is not None:
        return [], blocked

    term = query.strip()
    if not term:
        return [], "No search term was given."

    try:
        stories = mediacloud.search_stories(term, days=days)
        total = mediacloud.count_stories(term, days=days)
    except mediacloud.MediaCloudError as exc:
        text = str(exc)
        return [], (_RATE_LIMIT_NOTE if "429" in text or "rate" in text.lower() else text)

    rows = [story.as_dict() for story in stories]
    if not rows:
        return [], (
            f"No Maine outlet published a story matching {term!r} in the last {days} days. "
            + _MEDIACLOUD_CAVEAT
        )

    shown = f"Showing {len(rows)} of {total} matching stories from the last {days} days. "
    return rows, shown + _MEDIACLOUD_CAVEAT


def town_mention_counts(store: QueryStore, municipality: str, days: int = 365) -> FetchResult:
    """How often Maine outlets mentioned a town, as a coverage-intensity proxy.

    A count, not a coverage claim. It measures how often a place is written
    about, which correlates with coverage but is not the same thing: a single
    disaster can produce more mentions than a year of selectboard reporting.
    """
    from src.geo.gazetteer import Gazetteer
    from src.geo.store import GeoStore
    from src.sources import mediacloud

    if (blocked := _mediacloud_guard()) is not None:
        return [], blocked

    town = municipality.strip()
    if not town:
        return [], "No municipality name was given."

    # Refuse the names that would produce confidently wrong numbers. Maine has
    # towns called China, Mexico, Norway, Paris and Belfast; a keyword count
    # cannot tell the town from the country, and reporting the total as though
    # it were local coverage would be a fabricated finding.
    geo = GeoStore()
    if geo.is_ingested():
        gazetteer = Gazetteer(geo.read_municipalities())
        if gazetteer.is_nonlocal_homonym(town):
            return [], (
                f"{town!r} is also a well-known place outside Maine, so a keyword count "
                "cannot separate mentions of the Maine town from mentions of the other "
                "place. Counting it would produce a confidently wrong number. This name "
                "needs manual review or co-occurrence rules before it can be measured."
            )

    try:
        total = mediacloud.count_stories(f'"{town}"', days=days)
    except mediacloud.MediaCloudError as exc:
        text = str(exc)
        return [], (_RATE_LIMIT_NOTE if "429" in text or "rate" in text.lower() else text)

    rows: Rows = [
        {
            "town": town,
            "stories_mentioning": total,
            "window_days": days,
            "from": mediacloud.PROVENANCE,
        }
    ]
    return rows, _MEDIACLOUD_CAVEAT


def maine_news_sources(store: QueryStore) -> FetchResult:
    """The Maine outlets Media Cloud has catalogued.

    An independent census. A source listed here and absent from our registry is
    a measurable gap in our collection rather than a judgement call.
    """
    from src.sources import mediacloud

    if (blocked := _mediacloud_guard()) is not None:
        return [], blocked

    try:
        rows = mediacloud.list_sources()
    except mediacloud.MediaCloudError as exc:
        text = str(exc)
        return [], (_RATE_LIMIT_NOTE if "429" in text or "rate" in text.lower() else text)

    in_registry = {entry.name.casefold() for entry in store.registry()}
    note = (
        f"{len(rows)} Maine outlets catalogued by Media Cloud. Our own registry holds "
        f"{len(in_registry)}. " + _MEDIACLOUD_CAVEAT
    )
    return rows[:MAX_ROWS], note
