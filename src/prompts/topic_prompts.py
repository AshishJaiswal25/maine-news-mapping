"""Topic classification for news stories: the categories and their prompt text.

The ten categories are the research team's list of local information needs,
kept in their wording; ``other`` is ours, so a story that fits none of them is
recorded as such rather than forced into the nearest one.

Each story gets one ``main`` topic, what the story is chiefly about, and any
number of ``also`` topics it substantially covers. Counts in the interface use
the main topic alone, so every story is counted exactly once whatever filters
are on; the ``also`` topics are kept for analysis and shown on each story.

The same text serves two calls. The geotag call carries it alongside the place
instructions, so new stories get places and topics in one request; the
topics-only call (``python main.py news topics``) uses it to backfill stories
geotagged before topics existed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Topic:
    id: str
    label: str
    covers: str
    #: For narrow places in the interface, such as matrix column headers.
    short: str


TOPICS: tuple[Topic, ...] = (
    Topic(
        "public_safety",
        "Emergencies and public safety",
        "storms, power outages, fires, crime",
        "Public safety",
    ),
    Topic(
        "health",
        "Health",
        "local health care, clinics, outbreaks, mental health and substance use",
        "Health",
    ),
    Topic(
        "education",
        "Schools and education",
        "school boards, budgets, school news",
        "Schools",
    ),
    Topic(
        "transportation",
        "Transportation",
        "roads, bridges, ferries, public transit",
        "Transport",
    ),
    Topic(
        "economy",
        "Jobs, housing, and cost of living",
        "local employers, housing costs, fishing, farming, and forestry",
        "Jobs & housing",
    ),
    Topic(
        "environment",
        "Environment",
        "climate, water quality, conservation, land use",
        "Environment",
    ),
    Topic(
        "community_services",
        "Community services and events",
        "town services, library, where to get help, local events",
        "Services & events",
    ),
    Topic(
        "government",
        "Local government and elections",
        "select board, town meeting, taxes, candidates",
        "Government",
    ),
    Topic(
        "sports",
        "Sports and recreation",
        "high school and youth sports, outdoor recreation",
        "Sports & rec",
    ),
    Topic(
        "community_life",
        "Community life",
        "arts, culture, obituaries, milestones",
        "Community life",
    ),
    Topic(
        "other",
        "Other",
        "fits none of the categories above",
        "Other",
    ),
)

TOPIC_IDS: tuple[str, ...] = tuple(topic.id for topic in TOPICS)

_TOPIC_RULES = """\
Topics: classify the story into the categories below, by what it is about, \
not by where it appeared or which section it ran in.

- main: the one category the story is chiefly about.
- also: any other categories the story substantially covers, at most three. \
Leave it empty when one category covers the story; do not add a category for a \
passing mention.
- A storm that closes schools is main "public_safety", also "education". A \
select board vote on a school budget is main "government", also "education". \
An obituary is "community_life".
- Maine state government and statewide elections count as "government". \
Use "other" only when no category fits, for example national politics, \
national business news or celebrity news. Never put "other" in also.

Categories, as "id: label (what it covers)":
"""


def topic_lines() -> str:
    return "\n".join(f"{t.id}: {t.label} ({t.covers})" for t in TOPICS)


def topic_rules() -> str:
    """The topic instructions and category list, byte-stable for caching."""
    return f"{_TOPIC_RULES}{topic_lines()}\n"


_TOPICS_ONLY_INTRO = """\
You classify Maine news stories by topic for a research map of local news \
coverage across Maine's municipalities. Read each story and return its topics.

"""


def topics_system() -> str:
    return _TOPICS_ONLY_INTRO + topic_rules()


def topics_property() -> dict[str, Any]:
    """The ``topics`` object of a structured-output schema."""
    return {
        "type": "object",
        "properties": {
            "main": {"type": "string", "enum": list(TOPIC_IDS)},
            "also": {"type": "array", "items": {"type": "string", "enum": list(TOPIC_IDS)}},
        },
        "required": ["main", "also"],
        "additionalProperties": False,
    }


def topics_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"topics": topics_property()},
        "required": ["topics"],
        "additionalProperties": False,
    }


def clean_topics(parsed: dict[str, Any]) -> tuple[str, list[str]] | None:
    """(main, also) from a model answer, or None if it has no usable main topic.

    Structured output already constrains the ids; this guards the rules the
    schema cannot express: no duplicates, ``main`` never repeated in ``also``,
    ``other`` never a secondary topic, and at most three secondary topics.
    """
    topics = parsed.get("topics") or {}
    main = topics.get("main")
    if main not in TOPIC_IDS:
        return None
    also: list[str] = []
    for topic in topics.get("also") or []:
        if topic in TOPIC_IDS and topic not in (main, "other") and topic not in also:
            also.append(topic)
    return main, also[:3]
