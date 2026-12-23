"""The conversational query agent.

Flow: bind the fetch tools, let the model choose and call them, then run one
final constrained call that writes prose from the returned rows and nothing
else. Reuses ``agent.executor`` for both halves.

The structural guarantee lives in ``_assemble``. The model produces only prose
and an optional "this cannot be answered" reason; the survey note, the fetch
audit trail, and the rows are all assembled from recorded execution. The model
is therefore unable to omit, soften, or paraphrase the caveat about what has
actually been surveyed, which is the one thing that must never be lost.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.agent import executor
from src.models.llm_client import UsageTracker, build_chat_model
from src.news.compare import DEFAULT_CHARTS
from src.query import fetches, geo_fetches, memory, news_fetches, progress
from src.query.schemas import (
    Answer,
    ChartId,
    Comparison,
    FetchRecord,
    HistoryTurn,
    MapSpec,
    SurveyNote,
)
from src.query.store import QueryStore, build_query_store
from src.utils.config import Effort
from src.utils.logger import get_logger
from src.vocab import Medium, OutletStatus, OwnershipType

log = get_logger(__name__)

QUERY_SYSTEM = """\
You answer questions about the Maine News Ecosystem Map for people who are not \
data analysts: town managers, newsroom editors, grant officers, community \
organizers, and researchers.

HOW YOU WORK

You have a fixed set of fetch tools over the collected dataset. You do not write \
queries and you cannot invent new ones. Choose the fetch that answers the \
question, call it, and answer from what it returns.

GROUNDING - THIS IS THE WHOLE JOB

The answer text states only what the returned rows support. You know a great \
deal about Maine and about journalism from your training; none of it belongs in \
the answer text. If a fetch returns nothing, the answer is that we have no record \
of it - not what you believe to be true.

Never fill a gap with a plausible guess. A town manager may act on what you say.

GENERAL KNOWLEDGE, ALWAYS TAGGED

Some questions are not about this project's data at all: what a news desert \
is, Maine's capital, how local papers make money. You may answer those from your \
own knowledge, but only in the separate general_knowledge field, which the \
interface shows under a "General knowledge" tag. It never goes in the answer \
text.

  - When no fetch covers the question, leave the text empty and answer in \
general_knowledge alone. Still call a fetch first if one might cover it.
  - Beside a data answer, general_knowledge may add brief background the \
reader needs - a definition, a piece of context - never a figure.
  - Never use it for what the data is for: story counts, which towns or outlets \
cover what, whether a place is a news desert, anything about coverage in Maine. \
Those come only from fetches; when a fetch returns nothing, the answer is that \
we have no record, not a guess under the tag.
  - Keep it short, say plainly when you are unsure, and never present it as a \
finding of this project.

ABSENCE OF DATA IS NOT ABSENCE OF NEWS

This dataset is early and covers only the scopes that have been surveyed. When a \
fetch returns no rows, that means one of two very different things:

  - no outlet covers that town, within a scope we surveyed; or
  - we have not surveyed that area at all.

Never state or imply the first when the second is the case. Call survey_status \
whenever a question about the registry turns on something being absent, and say \
plainly which situation applies. A caveat is attached to every answer \
automatically, so do not worry about repeating it - but your prose must not \
contradict it.

THREE KINDS OF EVIDENCE, NEVER MIXED

Your tools read from three different places and you must always make clear which \
one an answer rests on.

  1. THE NEWS WINDOW - every story Media Cloud indexed from Maine outlets over \
the recent window (up to the last 90 days; the tools give its exact dates), each \
read by Claude, tagged to the Maine places it is about and \
classified by topic. This is what the News map and Network tab show. The \
news_* tools read it. Use it first for questions about what got covered: which \
towns had stories, what a town's news was about, which outlets cover which \
topics, where coverage is thin.
  2. OUR REGISTRY - outlets a person reviewed and approved. Small, early, often \
empty. When it has something, it is verified. Use it for who an outlet is: \
ownership, medium, operating status, formal coverage area.
  3. THE MEDIA CLOUD ARCHIVE - live keyword search of the same external index, \
over any period. Use it for questions the window does not cover, such as older \
news or a topic over months.

For the news window, attribute it with its dates: "between Sep 30 and Oct 6, \
Maine outlets indexed by Media Cloud published...". A town with no story in the \
window had none in that index - many small weeklies are not indexed - so say "had \
no story in the indexed outlets in that period", never that it has no news or is a news \
desert. The tools' notes give the exact window and counts; use them.

When you use the archive, attribute it: say "Media Cloud indexes..." or \
"published stories show...", never "our data shows". An archive mention count \
is not a coverage claim. A town appearing rarely may simply be a town whose \
paper Media Cloud does not index.

These questions are worth answering from the archive: what is being written \
about, recent news on a topic, how much attention a place gets. These are not: \
who owns an outlet, whether an outlet still operates, which towns an outlet \
formally covers.

WHEN A QUESTION CANNOT BE ANSWERED

Some important questions cannot be answered from the current data, such as \
how coverage compares against health and economic indicators. The fetch tools \
will tell you so and explain what is missing. Relay that plainly and say what \
would be needed. This is a useful answer, not a failure, and it is far better \
than a number that looks authoritative.

NEWS DESERTS

For questions about news deserts, call news_desert_status. It classifies every \
place by the project's rule: covered (about one story a month on local \
government or schools), thin, civic desert (stories, but none about government \
or schools), news desert (no story at all), and "can't tell" where the index \
cannot see the place's local papers. State the rule in a phrase, say it \
measures Media Cloud's index, and when the note says the window is provisional, \
say so. Never call a "can't tell" place a desert, and never treat unorganized \
territories or tribal nations as deserts: they are reported separately.

MAINE'S GEOGRAPHY

For facts about Maine's places themselves rather than their news - how many \
counties it has, which county a town is in, how many towns or plantations a \
county has, populations, land area, a town's House and Senate districts - call \
maine_places. It reads the project's Census boundary and population data, so \
these answers are grounded like any other. They are facts about the places, not \
about coverage; give populations as the Census estimate the note names.

COMPARING PLACES

When a question sets two to four places side by side - "what is the difference \
between Bangor and Lewiston", "how does Washington County compare with \
Aroostook", "House District 7 against District 24", "Portland against the rest \
of the state" - call news_compare_places once, with every region in it, in the \
order the person named them. It draws them on the map in their own colours and \
returns the charts; do not call other fetches for the same numbers.

A region is one place or a named group of places. Read what the person means:

  - A town, county or district is one place: ["Bangor"], ["Washington County"], \
["House District 7"], ["Senate District 30"].
  - The whole state as a baseline is ["Maine"]. "The rest of Maine" - \
everywhere except the other places - is ["rest of Maine"]; use it for "X \
versus the rest of the state", and never work it out by subtracting.
  - An area that is not one unit - "the Midcoast", "Downeast", "northern Maine", \
"the Bangor area" - is a group: give it the person's name for it and the \
counties or towns you take it to mean, and say in the answer which ones you \
used, since there is no official boundary. If you cannot tell what an area \
covers, ask rather than guess.
  - "Hancock" alone is the town; say "Hancock County" for the county. A bare \
"District 7" needs House or Senate: ask.

Then pick the charts that answer the question, most telling first, in \
`charts`: stories (how many stories), per_resident (the same for the \
population, which is fairer between places of very different size), topics \
(what the stories were about), weekly (stories a week), deserts (residents by \
desert category, for counties, districts and groups), outlets (how many \
outlets wrote about each). Two to four is plenty. Lead the prose with the \
difference that matters, with its numbers, and say when places differ so much \
in size that per-resident figures are the fair comparison.

FOLLOW-UPS

Earlier turns of the conversation come before the question, each answer with \
the fetches it rested on. Use them to resolve what a follow-up leaves out: \
"what about Lubec?" or "and for schools?" asks the earlier fetch again with \
the place or topic changed. Call the fetch again rather than repeating numbers \
from an earlier answer, so every figure in this answer comes from this turn's \
rows.

STYLE

Answer in plain language, for someone who is not a data analyst. Name specific \
outlets and towns from the rows rather than summarizing vaguely. No preamble \
about what you are about to do.

Your answer is rendered as markdown, so use it - but lightly:

  - Lead with one short sentence that answers the question directly. Someone \
who reads only that line should have the answer.
  - When there are several distinct findings, use a bulleted list and start \
each bullet with a bold two-or-three-word label for what it covers.
  - Keep any caveat as a final short paragraph, not a bullet. It qualifies the \
whole answer rather than one item of it.

Do not use headings, tables, or nested lists. A table of rows is already \
displayed beneath your answer, so never restate the rows in prose - pick out \
what matters and let the table carry the detail.

Three to six bullets is plenty. If you find yourself writing more, you are \
listing the rows instead of reading them.\
"""

# Fetches over Maine's geography, which make no claim about coverage.
GEOGRAPHY_FETCHES = ("maine_places",)

EXTRACT_INSTRUCTION = (
    "Now write the answer. The text uses only what the fetches returned. Anything "
    "from your own knowledge goes in general_knowledge, never in the text; when the "
    "fetches say nothing about the question, leave the text empty and answer there. "
    "If the question needs data the project does not have, set unanswerable_reason "
    "and explain what is missing rather than guessing."
)


# --- Fetch argument schemas -------------------------------------------------
# One per fetch. Explicit rather than inferred so the descriptions the model
# sees are written for it, not derived from Python signatures.


class _NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _TownArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    municipality: str = Field(description="Maine town or city name, e.g. 'Machias'.")


class _OutletArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet_name: str = Field(description="Full or partial outlet name.")


class _FindOutletsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name_contains: str | None = Field(default=None, description="Substring of the name.")
    medium: str | None = Field(
        default=None,
        description="One of: " + ", ".join(sorted(m.value for m in Medium)),
    )
    status: str | None = Field(
        default=None,
        description="One of: " + ", ".join(sorted(s.value for s in OutletStatus)),
    )
    ownership_type: str | None = Field(
        default=None,
        description="One of: " + ", ".join(sorted(o.value for o in OwnershipType)),
    )
    funding_model: str | None = Field(default=None, description="e.g. philanthropy, advertising.")


class _NewsDesertArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_population: int = Field(default=0, ge=0, description="Ignore towns below this population.")


class _CompareArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    indicator: str = Field(description="Indicator to compare, e.g. 'opioid overdoses'.")


class _NewsSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(description="Search term, e.g. 'school budget' or 'Machias'.")
    days: int = Field(default=180, ge=1, le=3650, description="How far back to search.")


class _MentionCountArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    municipality: str = Field(description="Maine town or city name.")
    days: int = Field(default=365, ge=1, le=3650)


_TOPIC_FIELD = (
    "Optional topic: by each story's main topic. One of: " + news_fetches.TOPIC_HELP + "."
)


class _NewsStoriesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    place: str | None = Field(
        default=None,
        description="A Maine town, plantation or county, e.g. 'Machias' or 'Washington County'.",
    )
    topic: str | None = Field(default=None, description=_TOPIC_FIELD)
    outlet: str | None = Field(
        default=None, description="Part of an outlet's web domain, e.g. 'bangordailynews'."
    )
    keyword: str | None = Field(default=None, description="A word or phrase in the headline.")
    include_mentions: bool = Field(
        default=False,
        description="Also count stories that only mention the place in passing.",
    )
    limit: int = Field(default=40, ge=1, le=200)


class _NewsRankingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order: Literal["most", "none"] = Field(
        default="most",
        description='"most": towns with the most stories. "none": towns with no story.',
    )
    topic: str | None = Field(default=None, description=_TOPIC_FIELD)
    county: str | None = Field(default=None, description="Optional Maine county, e.g. 'Hancock'.")
    include_mentions: bool = Field(
        default=False, description="Count passing mentions as well as main subjects."
    )
    include_sparse: bool = Field(
        default=False,
        description="Include unorganized territories and gores, which have few or no residents.",
    )
    limit: int = Field(default=25, ge=1, le=200)


class _NewsOutletArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet: str | None = Field(
        default=None,
        description="Part of one outlet's web domain for its detail; omit to compare all outlets.",
    )
    include_out_of_state: bool = Field(
        default=False,
        description="Include national and out-of-state stories, not only stories about Maine.",
    )


class _MainePlacesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    place: str | None = Field(
        default=None,
        description="One town, city, plantation or county, for its facts, e.g. 'Machias'.",
    )
    county: str | None = Field(
        default=None, description="List the places in one county, e.g. 'Washington'."
    )
    unit: Literal["counties", "places"] = Field(
        default="counties",
        description=(
            "With no place or county: 'counties' lists Maine's counties; 'places' lists "
            "its towns, cities, plantations and other subdivisions statewide."
        ),
    )
    kind: str | None = Field(
        default=None,
        description=(
            "Only places of one kind: city, town, plantation, township, unorganized, "
            "reservation, gore."
        ),
    )
    order: Literal["population", "name", "area"] = "population"
    limit: int = Field(default=40, ge=1, le=200)


class _NewsDesertArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    county: str | None = Field(default=None, description="Optional Maine county, e.g. 'Hancock'.")
    category: str | None = Field(
        default=None,
        description=(
            "Optional category: covered, thin, civic desert, news desert, can't tell, "
            "or 'desert' for both kinds of desert. Omit for a count per category."
        ),
    )
    limit: int = Field(default=40, ge=1, le=200)


class _CompareRegionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(
        default=None,
        description="What to call a group, e.g. 'Midcoast'. Omit for a single place.",
    )
    places: list[str] = Field(
        min_length=1,
        max_length=16,
        description=(
            "The places it is made of: towns, counties ('Knox County'), districts "
            "('House District 7', 'Senate District 30'), ['Maine'] for the whole state, "
            "or ['rest of Maine'] for everywhere outside the other regions."
        ),
    )


class _NewsCompareArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    regions: list[_CompareRegionArgs] = Field(
        min_length=2, max_length=4, description="Two to four regions, in the order named."
    )
    topic: str | None = Field(default=None, description=_TOPIC_FIELD)
    include_mentions: bool = Field(
        default=False, description="Also count stories that only mention a place in passing."
    )


# Escape sequences the model sometimes emits as literal characters inside a
# JSON string value, which then survive into the rendered answer as a visible
# "\n" or "—". Intermittent, so it cannot be left to chance.
_LITERAL_UNICODE_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_LITERAL_WHITESPACE_ESCAPE = re.compile(r"\\([nrt])")
_WHITESPACE_CHARS = {"n": "\n", "r": "\r", "t": "\t"}
# LaTeX dashes. "\ndash" inside a JSON string parses as a newline then "dash",
# so both that and the literal command are matched. A dash after a space is a
# parenthetical one; without a space it joins a compound ("Media Cloud-indexed").
_LATEX_DASH = re.compile(r"(?P<space> ?)(?:\\(?P<kind>[nm])|\n)dash\b ?")


def _latex_dash(match: re.Match[str]) -> str:
    if match.group("space"):
        return " \u2014 "
    return "\u2014" if match.group("kind") == "m" else "\u2013"


def _decode_stray_escapes(text: str) -> str:
    """Turn literal escape sequences back into the characters they denote.

    Targeted rather than a blanket ``unicode_escape`` decode, which would
    mangle genuine non-ASCII text. The trade-off accepted here is that prose
    legitimately containing a backslash followed by 'n' would be altered; in
    answers about Maine newsrooms that does not occur, whereas the model
    artifact does.
    """
    text = _LITERAL_UNICODE_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)
    text = _LATEX_DASH.sub(_latex_dash, text)
    return _LITERAL_WHITESPACE_ESCAPE.sub(lambda m: _WHITESPACE_CHARS[m.group(1)], text)


def _safely(listener: Callable[[str], None], label: str) -> None:
    """Tell a progress listener something; its failure is never the answer's."""
    try:
        listener(label)
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("query.progress_failed", error=str(exc))


def _plain(value: Any) -> Any:
    """A model argument as plain data."""
    return value.model_dump(exclude_none=True) if isinstance(value, BaseModel) else value


class _ModelAnswer(BaseModel):
    """What the model is allowed to produce.

    Deliberately narrow. The survey note, rows, and audit trail are assembled
    from recorded execution rather than asked for, so they cannot be softened.
    """

    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        max_length=4000,
        description="What the fetched rows support, and nothing else. Empty when they say "
        "nothing about the question.",
    )
    general_knowledge: str | None = Field(
        default=None,
        max_length=2000,
        description="An answer or background from your own knowledge, not the fetched "
        "rows. Shown under a 'General knowledge' tag. Never coverage facts or figures "
        "about Maine's news.",
    )
    unanswerable_reason: str | None = None
    suggested_visual: Literal["none", "table", "bar"] = "table"
    visual_label_field: str | None = None
    visual_value_field: str | None = None
    charts: list[ChartId] = Field(
        default_factory=list,
        max_length=4,
        description=(
            "For a comparison only: which of its charts to show, most telling first. "
            "stories, per_resident, topics, weekly, deserts, outlets."
        ),
    )

    @field_validator("text", "general_knowledge", "unanswerable_reason")
    @classmethod
    def _clean_escapes(cls, value: str | None) -> str | None:
        return _decode_stray_escapes(value) if value else value


class QueryAgent:
    """Answers natural-language questions about the collected dataset."""

    def __init__(
        self,
        store: QueryStore | None = None,
        *,
        tracker: UsageTracker | None = None,
    ) -> None:
        self.store = store or build_query_store()
        self.tracker = tracker or UsageTracker()
        # Medium effort: routing a question to one of nine fetches is a much
        # narrower judgment than open-ended discovery, and this path is
        # interactive so latency is visible to the user.
        self.model = build_chat_model(effort=Effort.MEDIUM, max_tokens=4096)

    def _build_tools(
        self,
        recorder: list[FetchRecord],
        maps: list[MapSpec] | None = None,
        comparisons: list[Comparison] | None = None,
        on_step: Callable[[str], None] | None = None,
    ) -> list[StructuredTool]:
        """Wrap each fetch as a tool that records its own invocation.

        ``on_step`` hears each fetch as it starts, in words for the reader.
        """
        drawn = maps if maps is not None else []
        compared = comparisons if comparisons is not None else []

        def announce(name: str, arguments: dict[str, Any]) -> None:
            if on_step is not None:
                _safely(on_step, progress.step_label(name, arguments))

        def compare_places(**kwargs: Any) -> dict[str, Any]:
            # Nested arguments arrive as models; the record keeps plain data,
            # so it serializes and the place chips can read the regions.
            arguments: dict[str, Any] = {
                key: [_plain(item) for item in value] if isinstance(value, list) else value
                for key, value in kwargs.items()
            }
            announce("news_compare_places", arguments)
            try:
                rows, note, spec, comparison = news_fetches.news_compare_places(
                    news_fetches.open_news_store(),
                    regions=arguments["regions"],
                    topic=arguments.get("topic"),
                    include_mentions=bool(arguments.get("include_mentions", False)),
                )
            except news_fetches.NewsUnavailableError as exc:
                rows, note, spec, comparison = [], str(exc), None, None
            recorder.append(
                FetchRecord(
                    fetch="news_compare_places",
                    arguments=arguments,
                    row_count=len(rows),
                    note=note,
                )
            )
            if spec is not None:
                drawn.append(spec)
            if comparison is not None:
                compared.append(comparison)
            log.info("query.fetch", fetch="news_compare_places", rows=len(rows), note=bool(note))
            return {"rows": rows, "note": note}

        def wrap_news(
            name: str,
            description: str,
            args_schema: type[BaseModel],
            fn: Callable[..., news_fetches.NewsFetchResult],
        ) -> StructuredTool:
            def run(**kwargs: Any) -> dict[str, Any]:
                announce(name, kwargs)
                try:
                    rows, note, spec = fn(news_fetches.open_news_store(), **kwargs)
                except news_fetches.NewsUnavailableError as exc:
                    rows, note, spec = [], str(exc), None
                recorder.append(
                    FetchRecord(fetch=name, arguments=kwargs, row_count=len(rows), note=note)
                )
                # The map is kept from the fetch itself, never from the model, so
                # the one drawn beside an answer is the measured one.
                if spec is not None:
                    drawn.append(spec)
                log.info("query.fetch", fetch=name, rows=len(rows), note=bool(note))
                return {"rows": rows, "note": note}

            return StructuredTool.from_function(
                func=run,
                name=name,
                description=description,
                args_schema=args_schema,
            )

        def wrap(
            name: str,
            description: str,
            args_schema: type[BaseModel],
            fn: Callable[..., fetches.FetchResult],
        ) -> StructuredTool:
            def run(**kwargs: Any) -> dict[str, Any]:
                announce(name, kwargs)
                rows, note = fn(self.store, **kwargs)
                recorder.append(
                    FetchRecord(fetch=name, arguments=kwargs, row_count=len(rows), note=note)
                )
                log.info("query.fetch", fetch=name, rows=len(rows), note=bool(note))
                # The note is returned to the model as well as recorded: it is
                # what tells the model whether an empty result means "nothing
                # matched" or "this cannot be computed".
                return {"rows": rows, "note": note}

            return StructuredTool.from_function(
                func=run,
                name=name,
                description=description,
                args_schema=args_schema,
            )

        return [
            wrap_news(
                "news_window_summary",
                "What the news window holds: its dates, how many stories and outlets, "
                "how many towns had a story, and how Maine stories split by topic. A "
                "good first call for broad questions about recent coverage.",
                _NoArgs,
                news_fetches.news_window_summary,
            ),
            wrap_news(
                "news_stories",
                "Stories from the news window, newest first, filtered by any mix of "
                "place, topic, outlet and headline keyword. Each row has the headline, "
                "outlets, main topic, the places it is about and a link; with a place, "
                "also the quote showing why it was tagged there. Use for 'what was the "
                "news in X', 'what did outlet Y write about Z'.",
                _NewsStoriesArgs,
                news_fetches.news_stories,
            ),
            wrap_news(
                "news_place_ranking",
                "Towns ranked by how many stories in the news window were mainly about "
                "them - the most covered, or those with none - optionally for one topic "
                "or one county. Draws the counts on the map. Use for 'which towns got "
                "the most coverage', 'where is school news', 'which towns had no story'.",
                _NewsRankingArgs,
                news_fetches.news_place_ranking,
            ),
            wrap_news(
                "news_outlet_topics",
                "What each outlet covered in the news window, by main topic. Name one "
                "outlet for its topic mix and a map of the places it wrote about; omit "
                "it to compare every outlet.",
                _NewsOutletArgs,
                news_fetches.news_outlet_topics,
            ),
            wrap_news(
                "news_desert_status",
                "Each place's category on the news desert map: covered, thin, civic "
                "desert, news desert, or can't tell, with its story counts and "
                "population. Omit category for how many places and residents fall in "
                "each; name one, optionally with a county, for the places in it.",
                _NewsDesertArgs,
                news_fetches.news_desert_status,
            ),
            StructuredTool.from_function(
                func=compare_places,
                name="news_compare_places",
                description=(
                    "Two to four places, or named groups of places, side by side over the "
                    "news window: stories, stories per resident, outlets, topic mix, stories "
                    "a week and the desert map's categories. Draws each region on the map in "
                    "its own colour and returns charts. Use for any 'compare', 'difference "
                    "between' or 'X versus Y' question about places."
                ),
                args_schema=_NewsCompareArgs,
            ),
            wrap(
                "maine_places",
                "Maine's own geography from the project's Census data: its 16 counties, "
                "its 529 towns, cities, plantations and unorganized places, which county "
                "each is in, populations, land area, and for one town its House and "
                "Senate districts. Use for questions about the places themselves: 'how "
                "many counties does Maine have', 'which county is Machias in', 'how many "
                "towns are in Washington County', 'the largest cities'.",
                _MainePlacesArgs,
                lambda store, **kwargs: geo_fetches.maine_places(**kwargs),
            ),
            wrap(
                "survey_status",
                "What has been surveyed so far, and when. Call this whenever the "
                "question turns on something being absent.",
                _NoArgs,
                lambda store: fetches.survey_status(store),
            ),
            wrap(
                "registry_summary",
                "Counts of approved outlets by medium and operating status.",
                _NoArgs,
                lambda store: fetches.registry_summary(store),
            ),
            wrap(
                "find_outlets",
                "Approved outlets matching optional filters on name, medium, status, "
                "ownership type, or funding model.",
                _FindOutletsArgs,
                fetches.find_outlets,
            ),
            wrap(
                "coverage_for_town",
                "Which outlets cover a named town, and how closely.",
                _TownArgs,
                lambda store, municipality: fetches.coverage_for_town(store, municipality),
            ),
            wrap(
                "towns_covered_by",
                "Which towns a named outlet covers.",
                _OutletArgs,
                lambda store, outlet_name: fetches.towns_covered_by(store, outlet_name),
            ),
            wrap(
                "ownership_concentration",
                "Outlet counts per owner, for ownership-concentration questions.",
                _NoArgs,
                lambda store: fetches.ownership_concentration(store),
            ),
            wrap(
                "news_deserts",
                "Towns with no primary coverage. Reports what is missing if it "
                "cannot yet be computed.",
                _NewsDesertArgs,
                lambda store, min_population=0: fetches.news_deserts(store, min_population),
            ),
            wrap(
                "compare_needs_to_supply",
                "Compare a community indicator against news supply.",
                _CompareArgs,
                lambda store, indicator: fetches.compare_needs_to_supply(store, indicator),
            ),
            wrap(
                "search_maine_news",
                "Search what Maine outlets actually published, by keyword, from the "
                "Media Cloud archive. Use this for questions about recent news, what is "
                "being written about, or whether a topic gets covered. Returns real "
                "headlines with sources and links. This is an EXTERNAL archive, not our "
                "reviewed registry - say so when you use it.",
                _NewsSearchArgs,
                lambda store, query, days=180: fetches.search_maine_news(store, query, days),
            ),
            wrap(
                "town_mention_counts",
                "How many stories Maine outlets published mentioning a town, as a rough "
                "measure of how much attention it gets. A count of mentions, not a "
                "coverage claim. External archive, not our registry.",
                _MentionCountArgs,
                lambda store, municipality, days=365: fetches.town_mention_counts(
                    store, municipality, days
                ),
            ),
            wrap(
                "maine_news_sources",
                "The Maine outlets catalogued by Media Cloud, as an independent census "
                "to compare against our own registry. External archive.",
                _NoArgs,
                lambda store: fetches.maine_news_sources(store),
            ),
        ]

    def _survey_note(self, records: list[FetchRecord] | None = None) -> SurveyNote:
        """Build the note from the store. Never model-generated.

        An answer drawn from the news window carries that window's caveat; the
        registry's "nothing surveyed" would be true of the registry and false of
        the stories the answer actually rests on.
        """
        coverage = self.store.survey_coverage()
        used_news = any(record.fetch.startswith("news_") for record in records or [])
        used_registry = any(
            not record.fetch.startswith("news_")
            and record.fetch
            not in (
                "search_maine_news",
                "town_mention_counts",
                "maine_news_sources",
                *GEOGRAPHY_FETCHES,
            )
            for record in records or []
        )
        if records and all(record.fetch in GEOGRAPHY_FETCHES for record in records):
            # Facts about the places themselves: complete, and no claim about
            # coverage, so neither the registry's nor the window's caveat fits.
            return SurveyNote(
                completeness="scoped",
                scopes_surveyed=coverage.scopes,
                last_surveyed_at=coverage.last_surveyed_at,
                outlets_in_registry=coverage.outlets_in_registry,
                pending_review=coverage.pending_review,
                caveat=(
                    "From the project's boundary data: U.S. Census county subdivisions "
                    "and population estimates. These describe the places, not their "
                    "news coverage."
                ),
            )
        if used_news:
            caveat = self._news_caveat()
            if used_registry and coverage.is_empty:
                caveat += " The outlet registry, a separate and reviewed source, is still empty."
            return SurveyNote(
                completeness="partial",
                scopes_surveyed=coverage.scopes,
                last_surveyed_at=coverage.last_surveyed_at,
                outlets_in_registry=coverage.outlets_in_registry,
                pending_review=coverage.pending_review,
                caveat=caveat,
            )

        if coverage.is_empty:
            caveat = (
                "No area has been surveyed yet and the outlet registry is empty. "
                "Nothing here should be read as evidence that coverage is absent."
            )
            completeness: Literal["none", "partial", "scoped"] = "none"
        else:
            scopes = ", ".join(coverage.scopes) or "unrecorded scopes"
            caveat = (
                f"Collection so far covers: {scopes}. "
                f"{coverage.outlets_in_registry} outlet(s) approved"
                + (
                    f", {coverage.pending_review} awaiting review. "
                    if coverage.pending_review
                    else ". "
                )
                + "Outside the surveyed scopes, absence of an outlet means it has not "
                "been looked for, not that none exists."
            )
            # Only "partial" is reachable today. Deciding that a question falls
            # inside a surveyed scope needs municipal boundaries to test a town
            # against a county, so "scoped" stays unreachable until those load.
            completeness = "partial"

        return SurveyNote(
            completeness=completeness,
            scopes_surveyed=coverage.scopes,
            last_surveyed_at=coverage.last_surveyed_at,
            outlets_in_registry=coverage.outlets_in_registry,
            pending_review=coverage.pending_review,
            caveat=caveat,
        )

    @staticmethod
    def _news_caveat() -> str:
        from src.news.query import CAVEAT

        try:
            store = news_fetches.open_news_store()
        except news_fetches.NewsUnavailableError as exc:
            return str(exc)
        counts = store.counts()
        window = news_fetches._window_title(store)
        return (
            f"From the news window, {window}: {counts['groups']:,} distinct stories from "
            f"{counts['outlets']} Maine outlets. {CAVEAT}"
        )

    def _assemble(
        self,
        model_answer: _ModelAnswer,
        records: list[FetchRecord],
        rows: list[dict[str, Any]],
        maps: list[MapSpec] | None = None,
        comparisons: list[Comparison] | None = None,
    ) -> Answer:
        """Combine model prose with code-derived facts."""
        comparison: Comparison | None = None
        if comparisons:
            # The charts are the fetch's; the model only picks which lead.
            comparison = comparisons[-1]
            available = [chart.id for chart in comparison.charts]
            shown = [c for c in dict.fromkeys(model_answer.charts) if c in available]
            if not shown:
                shown = [c for c in DEFAULT_CHARTS if c in available]
            comparison = comparison.model_copy(update={"shown": shown})
        has_rows = bool(rows)
        if maps:
            # A measured map from a news fetch outranks any visual the model
            # suggested. The last one drawn is the one the answer ended on.
            map_spec = maps[-1]
        elif model_answer.suggested_visual == "none" or not has_rows:
            map_spec = MapSpec(
                status="unavailable",
                kind="none",
                reason=("No rows to display." if not has_rows else "No visual suits this answer."),
            )
        else:
            map_spec = MapSpec(
                status="ready",
                kind=model_answer.suggested_visual,
                label_field=model_answer.visual_label_field,
                value_field=model_answer.visual_value_field,
            )

        return Answer(
            text=model_answer.text,
            fetches=records,
            rows=rows[: fetches.MAX_ROWS],
            survey_note=self._survey_note(records),
            map_spec=map_spec,
            focus=news_fetches.focus_places([record.arguments for record in records]),
            comparison=comparison,
            general_knowledge=(model_answer.general_knowledge or "").strip() or None,
            unanswerable_reason=model_answer.unanswerable_reason,
        )

    async def ask(
        self,
        question: str,
        history: list[HistoryTurn] | list[dict[str, Any]] | None = None,
        on_step: Callable[[str], None] | None = None,
    ) -> Answer:
        """Answer one question, grounded in fetched rows.

        ``history`` is the conversation so far; see :mod:`src.query.memory`.
        ``on_step`` hears what the agent is doing as it happens, for a reader
        who is waiting. It may be called from a worker thread.
        """
        records: list[FetchRecord] = []
        maps: list[MapSpec] = []
        comparisons: list[Comparison] = []
        tools = self._build_tools(records, maps, comparisons, on_step)

        # The system prompt and tools are identical for every question, and
        # the earlier conversation is identical to what the last question sent,
        # so both are read from the prompt cache whenever a question follows
        # another within five minutes. Only the new question is volatile.
        message_history = await executor.gather(
            self.model,
            tools=list(tools),
            system=QUERY_SYSTEM,
            task=question,
            history=memory.conversation_messages(memory.normalize(history)),
            tracker=self.tracker,
            # Answering needs one or two fetches. A higher ceiling here just
            # lets a confused turn spend money without improving the answer.
            max_iterations=4,
            cache_prompt=True,
        )
        if on_step is not None:
            _safely(on_step, progress.WRITING)
        model_answer = await executor.extract(
            self.model,
            _ModelAnswer,
            history=message_history,
            instruction=EXTRACT_INSTRUCTION,
            tracker=self.tracker,
            tools=list(tools),
            cache_prompt=True,
        )

        # Rows come from recorded execution, re-fetched from the tool messages'
        # source of truth rather than from anything the model echoed back.
        rows = self._collect_rows(message_history)

        answer = self._assemble(model_answer, records, rows, maps, comparisons)
        log.info(
            "query.answered",
            question=question[:120],
            fetches=[record.fetch for record in records],
            rows=len(answer.rows),
            grounded=answer.is_grounded,
            cost_usd=round(self.tracker.cost_usd, 5),
            calls=self.tracker.calls,
            input_tokens=self.tracker.input_tokens,
            cache_read_tokens=self.tracker.cache_read_tokens,
            cache_write_tokens=self.tracker.cache_write_tokens,
            output_tokens=self.tracker.output_tokens,
        )
        return answer

    @staticmethod
    def _collect_rows(message_history: list[Any]) -> list[dict[str, Any]]:
        """Pull rows out of the tool messages in the history.

        Read from ToolMessage payloads rather than from the model's own text, so
        the table the interface renders is what the fetch actually returned.
        """
        import ast

        collected: list[dict[str, Any]] = []
        for message in message_history:
            if getattr(message, "type", None) != "tool":
                continue
            content = message.content
            if isinstance(content, dict):
                payload = content
            elif isinstance(content, str):
                try:
                    payload = ast.literal_eval(content)
                except (ValueError, SyntaxError):
                    continue
            else:
                continue
            if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
                collected.extend(row for row in payload["rows"] if isinstance(row, dict))
        return collected
