"""Prompts for geotagging news stories to Maine municipalities.

The system prompt carries the full list of Maine's county subdivisions. That
looks like volatile data, but it is fixed for a TIGER vintage, sorted, and the
same for every story in a run - so it is exactly the kind of large stable
prefix prompt caching exists for, and it is what lets the model name a real
subdivision instead of a plausible one. The gazetteer still checks every name
it returns; the list makes a check failure rare, not unnecessary.

Per-story content goes in the user message only, so nothing variable precedes
the cache breakpoint.

The same call classifies each story by topic (``src.prompts.topic_prompts``),
so a story's places and topics come from one reading of it.
"""

from __future__ import annotations

from typing import Any

from src.geo.gazetteer import MAINE_COUNTIES
from src.geo.schemas import Municipality
from src.prompts.topic_prompts import topic_rules, topics_property

SCOPES = ("local", "regional", "statewide", "national", "not_maine")
ROLES = ("primary", "mentioned")

# Article bodies are capped well above a typical local story (a few thousand
# characters), so the cap only bites on very long features and is recorded.
MAX_ARTICLE_CHARS = 30_000

_INSTRUCTIONS = """\
You geotag Maine news stories for a research map of local news coverage across \
Maine's municipalities. For each story you identify which Maine places it is about, \
and what it is about.

What to return:

- places: Maine municipalities, plantations, townships and unorganized \
territories from the list below. Use the name exactly as listed and give its county.
  - role "primary": the story is about this place - events happen there, or it \
concerns that community's government, schools, businesses, people or institutions.
  - role "mentioned": named but not the subject - a person's hometown given in \
passing, a comparison, a list of many towns, a stop on a route.
  - evidence: a short verbatim quote (at most 20 words) from the headline or \
article that supports the tag.
- counties: Maine counties the story is about as a whole (for example "Aroostook \
County officials"), with the same role and evidence rules. Do not add a county \
merely because a tagged town lies in it.
- scope: "local" (one community), "regional" (several nearby communities or a \
county), "statewide" (Maine as a whole, state government, statewide issues), \
"national" (not specifically about Maine, even if carried by a Maine outlet), or \
"not_maine" (about somewhere else entirely).

Rules:

- Only tag places the text actually supports. If no Maine place is identifiable, \
return empty lists. An empty answer is correct far more often than a guess.
- The outlet's home town is context, not evidence. A Bangor paper's story about \
Augusta is about Augusta.
- A dateline (for example "MACHIAS -") is evidence the events happened there.
- Watch for names Maine shares with other things: Paris, Lebanon, Mexico, Peru, \
Poland, Norway, Belfast, Lincoln, Washington, Madison, Jackson, Franklin, Hancock, \
Bristol, Dayton, Columbia, Lisbon and others are Maine towns but are often a \
country, a person, a county, a US state or a city elsewhere. Tag them only when \
the Maine town is meant.
- Several names belong to more than one subdivision (for example Lincoln town in \
Penobscot County and Lincoln plantation in Oxford County). The county you give \
decides which one, so give the right one.
- "State House" and Maine state government stories are statewide; do not tag \
Augusta unless the story is about Augusta itself.
- When only a headline is available, tag only what the headline itself makes \
clear.

"""

_SUBDIVISIONS_HEADER = 'Maine county subdivisions, as "name | form | county":\n'


def municipality_lines(municipalities: list[Municipality]) -> str:
    """The subdivision list, sorted so the prompt is byte-stable."""
    rows = sorted(
        (m.name, m.muni_type.value, MAINE_COUNTIES.get(m.county_fips, m.county_fips))
        for m in municipalities
    )
    return "\n".join(f"{name} | {form} | {county}" for name, form, county in rows)


def geotag_system(municipalities: list[Municipality]) -> str:
    counties = ", ".join(sorted(MAINE_COUNTIES.values()))
    return (
        f"{_INSTRUCTIONS}{topic_rules()}\n{_SUBDIVISIONS_HEADER}"
        f"{municipality_lines(municipalities)}\n\nMaine's counties: {counties}.\n"
    )


def geotag_user(
    *,
    title: str,
    outlet: str,
    outlet_home: str | None,
    published_at: str,
    text: str | None,
) -> tuple[str, str]:
    """The per-story message, and which input it was based on."""
    if text:
        body = text[:MAX_ARTICLE_CHARS]
        basis = "full_text" if len(text) <= MAX_ARTICLE_CHARS else "full_text_truncated"
        article = f"<article>\n{body}\n</article>"
    else:
        basis = "headline_only"
        article = "<article>No article text is available; geotag from the headline only.</article>"

    message = (
        f"<outlet>{outlet}"
        + (f" (based in {outlet_home})" if outlet_home else "")
        + f"</outlet>\n<published>{published_at}</published>\n"
        f"<headline>{title}</headline>\n{article}"
    )
    return message, basis


def output_schema() -> dict[str, Any]:
    """JSON schema for structured output. Every field required, nothing extra."""

    def tagged(name_field: str) -> dict[str, Any]:
        properties: dict[str, Any] = {
            name_field: {"type": "string"},
            "role": {"type": "string", "enum": list(ROLES)},
            "evidence": {"type": "string"},
        }
        required = [name_field, "role", "evidence"]
        if name_field == "name":
            properties["county"] = {"type": "string"}
            required.insert(1, "county")
        return {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }

    return {
        "type": "object",
        "properties": {
            "scope": {"type": "string", "enum": list(SCOPES)},
            "places": {"type": "array", "items": tagged("name")},
            "counties": {"type": "array", "items": tagged("county")},
            "topics": topics_property(),
        },
        "required": ["scope", "places", "counties", "topics"],
        "additionalProperties": False,
    }
