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

from pydantic import BaseModel, ConfigDict, Field, model_validator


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


class MapLayer(BaseModel):
    """Where the geometry comes from.

    Three modes, in order of how much data crosses the wire:

    ``feature_service``  the frontend loads a hosted layer directly and we send
      only a URL, a filter, and a renderer. Nothing large is transferred. Not
      usable yet - no boundary layer has been published to ArcGIS.
    ``value_join``  the default here. The frontend loads the boundary set once
      from this service and joins ``values`` onto it by GEOID, so a recomputed
      score is a few kilobytes rather than a re-sent basemap.
    ``inline_geojson``  small ad-hoc results only.
    """

    model_config = ConfigDict(extra="forbid")

    mode: Literal["feature_service", "value_join", "inline_geojson"]
    feature_service_url: str | None = None
    definition_expression: str | None = Field(
        default=None, description="Server-side filter, e.g. \"county IN ('Washington')\"."
    )
    join_key: str = Field(
        default="geoid",
        description="Feature property the values map is keyed on. GEOID throughout.",
    )
    values: dict[str, float] = Field(
        default_factory=dict, description="Feature id to value, for value_join mode."
    )
    county_values: dict[str, float] | None = Field(
        default=None,
        description=(
            "County GEOID to value, when the source counted counties itself. Used "
            "instead of summing towns, which counts a two-town story twice."
        ),
    )
    categories: dict[str, str] | None = Field(
        default=None,
        description="Town GEOID to a category or region key, for a map of kinds, not amounts.",
    )
    county_categories: dict[str, str] | None = Field(
        default=None, description="County GEOID to region key, for the county view."
    )
    district_categories: dict[Literal["house", "senate"], dict[str, str]] | None = Field(
        default=None, description="Per chamber, district id to region key."
    )
    geojson: dict[str, Any] | None = None


class MapRenderer(BaseModel):
    """How to symbolize the layer.

    Extend the ``type`` enum to add a symbolization. Do not add a parallel tool:
    the frontend switches on exactly this field, and a second rendering path
    would have to reimplement the legend and popup handling.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["class_breaks", "heatmap", "graduated_symbol", "simple", "regions"]
    field: str | None = Field(default=None, description="Value field being symbolized.")
    breaks: list[float] = Field(
        default_factory=list, description="Class break upper bounds, ascending."
    )
    county_breaks: list[float] = Field(
        default_factory=list, description="Class breaks for the county view, ascending."
    )
    zero_style: Literal["alert", "quiet"] = Field(
        default="alert",
        description=(
            '"quiet" draws a measured zero in neutral grey: in a week of news most '
            "towns have no story, which is ordinary rather than alarming."
        ),
    )
    ramp: Literal["sequential", "diverging"] = "sequential"

    @model_validator(mode="after")
    def _breaks_ascend(self) -> MapRenderer:
        if self.breaks != sorted(self.breaks):
            raise ValueError(f"renderer breaks must ascend, got {self.breaks}")
        return self


class MapLegend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = ""
    show: bool = True
    zero_label: str | None = Field(
        default=None, description='Label for a measured zero, e.g. "no story this week".'
    )
    complete: bool = Field(
        default=False,
        description="Every unit was measured, so no area is drawn as not surveyed.",
    )


class MapPopup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title_field: str | None = None
    fields: list[str] = Field(default_factory=list)


class MapRegion(BaseModel):
    """One region of a comparison map. The interface colours it by its place
    in the list, the same colour its charts use."""

    model_config = ConfigDict(extra="forbid")

    key: str
    name: str


class MapSpec(BaseModel):
    """A rendering instruction for the interface.

    This is the input the agent emits for the ``render_map`` client tool. It
    describes what to draw; it never contains pixels.

    ``status`` and ``reason`` are the reason this is not simply the schema from
    the build brief. The interface must be able to explain why no map appeared
    rather than silently showing prose, and - more importantly - a choropleth
    drawn from the handful of town names that happen to appear in coverage
    claims would imply statewide survey coverage that does not exist. A spec
    that cannot say "not surveyed" cannot avoid that, so the field stays
    required and is checked below.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "unavailable"] = "unavailable"
    kind: Literal["none", "table", "bar", "choropleth", "points"] = "none"
    reason: str | None = Field(default=None, description="Why no map, when status is unavailable.")

    title: str = ""
    basemap: str = "gray-vector"
    extent: str = Field(default="maine", description="Named initial extent.")

    layer: MapLayer | None = None
    renderer: MapRenderer | None = None
    legend: MapLegend = Field(default_factory=MapLegend)
    popup: MapPopup = Field(default_factory=MapPopup)

    regions: list[MapRegion] = Field(
        default_factory=list, description="A comparison's regions, in the order they were named."
    )
    level: Literal["town", "county", "house", "senate"] | None = Field(
        default=None,
        description="The unit the map should switch to, when the answer is about that unit.",
    )

    # Retained for the non-map visuals, which need only two column names.
    label_field: str | None = None
    value_field: str | None = None
    caption: str | None = None

    @classmethod
    def none(cls, reason: str) -> MapSpec:
        """A spec for "no map here, and this is why".

        The reason is required rather than defaulted, so every blank map area in
        the interface can explain itself.
        """
        return cls(status="unavailable", kind="none", reason=reason)

    @model_validator(mode="after")
    def _status_is_coherent(self) -> MapSpec:
        """Refuse specs that would render as a misleading or blank map.

        Both directions are enforced. An ``unavailable`` spec without a reason
        gives the interface nothing to display, and a geographic spec marked
        ``ready`` without a layer would mount an empty map that looks like a
        finding of "no data anywhere".
        """
        if self.status == "unavailable":
            if not self.reason:
                raise ValueError("an unavailable map spec must say why in `reason`")
            return self

        if self.kind in ("choropleth", "points"):
            if self.layer is None:
                raise ValueError(f"a {self.kind} map marked ready needs a layer")
            if self.renderer is None:
                raise ValueError(f"a {self.kind} map marked ready needs a renderer")

            mode = self.layer.mode
            if mode == "feature_service" and not self.layer.feature_service_url:
                raise ValueError("feature_service mode needs feature_service_url")
            if mode == "value_join" and self.renderer.type == "regions":
                layer = self.layer
                if not (layer.categories or layer.county_categories or layer.district_categories):
                    raise ValueError("a regions map needs the places in each region")
            elif mode == "value_join" and not self.layer.values:
                raise ValueError("value_join mode needs a non-empty values map")
            if mode == "inline_geojson" and not self.layer.geojson:
                raise ValueError("inline_geojson mode needs geojson")

        return self


class FocusPlace(BaseModel):
    """A town or county an answer is about, for the map to fly to."""

    model_config = ConfigDict(extra="forbid")

    geoid: str
    name: str
    stories: int | None = Field(
        default=None, description="Stories mainly about the place in the window, as mapped."
    )


ChartId = Literal["stories", "per_resident", "topics", "weekly", "deserts", "outlets"]


class CompareRegion(BaseModel):
    """One region of a comparison: a place, or a named group of places."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(description="r1 to r4, in the order the question named them.")
    name: str
    kind: Literal["town", "county", "house", "senate", "state", "rest", "group"]
    parts: list[str] = Field(default_factory=list, description="Display names of its places.")
    population: int | None = None
    stories: int = 0


class ChartSeries(BaseModel):
    model_config = ConfigDict(extra="forbid")

    region: str = Field(description="The region key this series belongs to.")
    values: list[float | None]


class CompareChart(BaseModel):
    """One chart of a comparison, built from counts and never by the model.

    ``bars`` has one value per region; ``grouped`` and ``stacked`` one per
    category (topics, desert categories); ``lines`` one per week, the
    categories being each week's first day.
    """

    model_config = ConfigDict(extra="forbid")

    id: ChartId
    title: str
    form: Literal["bars", "grouped", "lines", "stacked"]
    unit: str
    categories: list[str] = Field(default_factory=list)
    category_ids: list[str] = Field(default_factory=list)
    series: list[ChartSeries]
    note: str | None = None


class Comparison(BaseModel):
    """Two to four regions side by side, with the charts that compare them.

    ``charts`` holds every chart the numbers support. ``shown`` is which of
    them the answer leads with, in order: the model's choice of what to show,
    never of what the charts say.
    """

    model_config = ConfigDict(extra="forbid")

    title: str
    window: str
    topic: str | None = None
    regions: list[CompareRegion]
    charts: list[CompareChart]
    shown: list[ChartId] = Field(default_factory=list)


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
    map_spec: MapSpec = Field(
        default_factory=lambda: MapSpec.none("No map was produced for this answer.")
    )
    focus: list[FocusPlace] = Field(
        default_factory=list,
        description=(
            "The towns or counties the fetches were scoped to, for the map to zoom "
            "to. Empty for a statewide question."
        ),
    )
    comparison: Comparison | None = Field(
        default=None, description="Set when the answer compares regions: its charts."
    )
    general_knowledge: str | None = Field(
        default=None,
        description=(
            "Said from the model's own knowledge rather than the fetched rows. The "
            "interface shows it apart from ``text``, under a 'General knowledge' tag."
        ),
    )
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


class HistoryFetch(BaseModel):
    """A fetch an earlier answer ran, as the interface received it."""

    model_config = ConfigDict(extra="ignore")

    fetch: str = Field(max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)


class HistoryTurn(BaseModel):
    """One earlier turn of the conversation.

    An assistant turn may carry the fetches its answer ran, so a follow-up such
    as "and for schools?" can see which place the last answer looked at rather
    than guess it from the prose.
    """

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(default="", max_length=8000)
    fetches: list[HistoryFetch] = Field(default_factory=list, max_length=8)


class AskRequest(BaseModel):
    """An incoming question from the interface."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=2000)
    # Prior turns, so follow-ups like "what about Lubec?" resolve. Bounded to
    # keep latency and cost predictable.
    history: list[HistoryTurn] = Field(default_factory=list, max_length=20)
