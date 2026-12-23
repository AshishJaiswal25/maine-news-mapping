"""What the Ask agent is doing, in words a reader can follow.

Each fetch the agent calls is announced to the interface as it starts, so a
wait of several seconds says "Comparing Bangor and Lewiston" rather than
cycling through generic filler. The words come from the fetch and its
arguments, never from the model, so they can only describe what actually ran.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.query.news_fetches import TOPIC_BY_ID, resolve_topic

READING = "Reading the question"
WRITING = "Writing the answer"


def _topic(arguments: dict[str, Any]) -> str:
    topic_id, _ = resolve_topic(arguments.get("topic"))
    return f" on {TOPIC_BY_ID[topic_id].short.lower()}" if topic_id else ""


def _listed(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _region(region: Any) -> str:
    if not isinstance(region, dict):
        return str(region)
    places = [str(place) for place in region.get("places") or []]
    return str(region.get("name") or _listed(places))


def _stories(a: dict[str, Any]) -> str:
    label = "Finding stories"
    if a.get("place"):
        label += f" about {a['place']}"
    label += _topic(a)
    if a.get("outlet"):
        label += f" from {a['outlet']}"
    if a.get("keyword"):
        label += f" mentioning “{a['keyword']}”"
    return label


def _ranking(a: dict[str, Any]) -> str:
    which = "with no story" if a.get("order") == "none" else "by how much coverage they got"
    where = f" in {a['county']}" if a.get("county") else ""
    return f"Ranking towns{where} {which}{_topic(a)}"


def _compare(a: dict[str, Any]) -> str:
    names = [_region(region) for region in a.get("regions") or []]
    return f"Comparing {_listed(names)}{_topic(a)}" if names else "Comparing places"


def _geography(a: dict[str, Any]) -> str:
    if a.get("place"):
        return f"Looking up {a['place']}"
    if a.get("county"):
        return f"Listing the places in {a['county']}"
    if a.get("unit") == "places":
        return "Listing Maine's towns and cities"
    return "Looking up Maine's counties"


_LABELS: dict[str, Callable[[dict[str, Any]], str]] = {
    "maine_places": _geography,
    "news_window_summary": lambda a: "Reading the news window's totals",
    "news_stories": _stories,
    "news_place_ranking": _ranking,
    "news_outlet_topics": lambda a: (
        f"Reading what {a['outlet']} covers"
        if a.get("outlet")
        else "Comparing what each outlet covers"
    ),
    "news_desert_status": lambda a: (
        "Checking the news desert map" + (f" for {a['county']}" if a.get("county") else "")
    ),
    "news_compare_places": _compare,
    "survey_status": lambda a: "Checking what has been surveyed",
    "registry_summary": lambda a: "Counting outlets in the registry",
    "find_outlets": lambda a: "Searching the outlet registry",
    "coverage_for_town": lambda a: (
        "Finding outlets that cover " + str(a.get("municipality", "the town"))
    ),
    "towns_covered_by": lambda a: f"Finding the towns {a.get('outlet_name', 'the outlet')} covers",
    "ownership_concentration": lambda a: "Counting outlets by owner",
    "news_deserts": lambda a: "Checking the registry for towns without coverage",
    "compare_needs_to_supply": lambda a: (
        f"Comparing {a.get('indicator', 'an indicator')} against news supply"
    ),
    "search_maine_news": lambda a: f"Searching Media Cloud for “{a.get('query', '')}”",
    "town_mention_counts": lambda a: (
        f"Counting Media Cloud mentions of {a.get('municipality', 'the town')}"
    ),
    "maine_news_sources": lambda a: "Listing the Maine outlets Media Cloud knows",
}


def step_label(fetch: str, arguments: dict[str, Any] | None = None) -> str:
    """A short present-tense line for a fetch that is starting."""
    describe = _LABELS.get(fetch)
    if describe is None:
        return "Looking something up"
    try:
        return describe(arguments or {})
    except Exception:  # pragma: no cover - a label must never break an answer
        return "Looking something up"
