"""The answer contract.

Every response carries three things beyond its prose: which fetches ran, the
rows they returned, and a ``SurveyNote``. The note is a required field rather
than an optional caveat, because the distinction it encodes - "no outlet covers
this town" versus "we have not surveyed this town" - is the one a fluent
paragraph most easily blurs, and the one with the worst consequences if it does.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FetchRecord(BaseModel):
    """One fetch that was executed, for auditability.

    Recorded so an answer can be reproduced exactly. No SQL appears here
    because none is generated - only a fetch name and its arguments.
    """

    model_config = ConfigDict(extra="forbid")

    fetch: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    row_count: int = 0
    note: str | None = Field(
        default=None,
        description="Set when a fetch could not be completed, with the reason.",
    )


class SurveyNote(BaseModel):
    """What has been surveyed, attached to every answer.

    ``completeness`` is the field the interface must render prominently:

    ``none``      nothing surveyed; no factual claim about coverage is possible
    ``partial``   some scopes surveyed; absence outside them means nothing
    ``scoped``    the question falls inside a surveyed scope; absence is a finding
    """

    model_config = ConfigDict(extra="forbid")

    completeness: Literal["none", "partial", "scoped"]
    scopes_surveyed: list[str] = Field(default_factory=list)
    last_surveyed_at: datetime | None = None
    outlets_in_registry: int = 0
    pending_review: int = 0
    caveat: str = Field(
        description=(
            "Plain-language statement of what the data does and does not cover. "
            "Rendered verbatim next to the answer; never omitted."
        )
    )


class MapSpec(BaseModel):
    """A rendering instruction for the interface.

    ``status`` exists so the interface can explain why no map appeared rather
    than silently showing prose. Choropleth output stays unavailable until
    municipal boundaries are loaded - drawing a coverage map from the handful of
    town names that happen to appear in coverage claims would imply statewide
    survey coverage that does not exist.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "unavailable"] = "unavailable"
    kind: Literal["none", "table", "bar", "choropleth", "points"] = "none"
    reason: str | None = Field(
        default=None, description="Why no map, when status is unavailable."
    )
    label_field: str | None = None
    value_field: str | None = None
    caption: str | None = None


class Answer(BaseModel):
    """A grounded response to one natural-language question."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        description=(
            "The answer, in plain language, stating only what the returned rows "
            "support. Cite specific outlet or town names from the rows rather "
            "than summarizing vaguely."
        )
    )
    fetches: list[FetchRecord] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(
        default_factory=list,
        description="The data behind the answer, for the interface to tabulate.",
    )
    survey_note: SurveyNote
    map_spec: MapSpec = Field(default_factory=MapSpec)
    unanswerable_reason: str | None = Field(
        default=None,
        description=(
            "Set when the question cannot be answered from collected data. "
            "Preferred over a hedged guess: name what is missing and what would "
            "be needed to answer it."
        ),
    )

    @property
    def is_grounded(self) -> bool:
        """Whether any fetch returned rows.

        An answer with prose but no rows and no ``unanswerable_reason`` is a
        defect - it means the model wrote from its own knowledge.
        """
        return any(record.row_count > 0 for record in self.fetches)


class AskRequest(BaseModel):
    """An incoming question from the interface."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=2000)
    # Prior turns, so follow-ups like "what about Lubec?" resolve. Bounded to
    # keep latency and cost predictable.
    history: list[dict[str, str]] = Field(default_factory=list, max_length=20)
