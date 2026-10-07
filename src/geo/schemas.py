"""Municipal geography contracts.

Attributes and geometry are separate models on purpose. A ranked answer about
news deserts needs 529 rows of attributes and no geometry at all; a choropleth
needs the geometry once and then never again. Carrying polygons through the
agent's context would be expensive and useless.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.vocab import MuniType

# Census Legal/Statistical Area Description codes seen in Maine, mapped to the
# project's vocabulary. LSADC rather than COUSUBCC is the primary discriminator
# because COUSUBCC collapses towns and plantations into a single T1 class, and
# Maine's 29 plantations are a distinct municipal form with distinct governance.
LSADC_TO_MUNI_TYPE: dict[str, MuniType] = {
    "25": MuniType.CITY,
    "31": MuniType.GORE,
    "39": MuniType.PLANTATION,
    "43": MuniType.TOWN,
    "44": MuniType.TOWNSHIP,
    "46": MuniType.UNORGANIZED,
    "86": MuniType.RESERVATION,
}

# Fallback when an unrecognized LSADC turns up, keyed on the coarser class code.
COUSUBCC_TO_MUNI_TYPE: dict[str, MuniType] = {
    "C5": MuniType.CITY,
    "T1": MuniType.TOWN,
    "Z1": MuniType.GORE,
    "Z2": MuniType.RESERVATION,
    "Z3": MuniType.UNORGANIZED,
}


def classify(lsadc: str, cousubcc: str) -> MuniType:
    """Map Census class codes to a municipal form.

    Unknown codes return ``OTHER`` rather than raising. A new code appearing in
    a future TIGER vintage should degrade one row to "other", not abort an
    ingestion of 529.
    """
    if lsadc in LSADC_TO_MUNI_TYPE:
        return LSADC_TO_MUNI_TYPE[lsadc]
    return COUSUBCC_TO_MUNI_TYPE.get(cousubcc, MuniType.OTHER)


class Municipality(BaseModel):
    """One Maine county subdivision.

    ``geoid`` is the project's universal join key: state (2) + county (3) +
    county subdivision (5). It is a string, never an integer, because leading
    zeros are significant and Maine's own FIPS is "23".
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    geoid: str = Field(min_length=10, max_length=10)
    name: str = Field(description='Bare name, e.g. "Brunswick".')
    full_name: str = Field(description='Name with its form, e.g. "Brunswick town".')
    muni_type: MuniType
    county_fips: str = Field(min_length=3, max_length=3)
    land_area_m2: int = Field(default=0, ge=0)
    water_area_m2: int = Field(default=0, ge=0)
    # Census-supplied interior point, guaranteed to fall inside the polygon.
    # Useful for labelling and for a point map; not a substitute for geometry.
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)

    @field_validator("geoid")
    @classmethod
    def _geoid_is_digits(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError(f"geoid must be 10 digits, got {value!r}")
        return value

    @property
    def county_geoid(self) -> str:
        """The 5-digit county GEOID this subdivision sits in."""
        return self.geoid[:5]

    @property
    def has_town_government(self) -> bool:
        """Whether an elected municipal government exists here.

        Unorganized territory and gores have no selectboard, no town meeting,
        and no municipal newsletter, so the absence of local coverage there
        means something different than it does in an organized town.
        """
        return self.muni_type not in (MuniType.UNORGANIZED, MuniType.GORE)


class County(BaseModel):
    """One Maine county.

    The coarser of the two units this project draws. Counties are too broad to
    locate a news desert - a single Maine county spans dozens of towns - but
    they are the unit most external datasets publish at, including the Medill
    State of Local News figures, so they are what our results get benchmarked
    against.

    ``geoid`` is the first five digits of every subdivision GEOID inside it,
    which is what makes rolling town values up to counties a string slice
    rather than a spatial join.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    geoid: str = Field(min_length=5, max_length=5)
    name: str = Field(description='Bare name, e.g. "Washington".')
    full_name: str = Field(description='Name with its form, e.g. "Washington County".')
    land_area_m2: int = Field(default=0, ge=0)
    water_area_m2: int = Field(default=0, ge=0)
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)

    @field_validator("geoid")
    @classmethod
    def _geoid_is_digits(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError(f"county geoid must be 5 digits, got {value!r}")
        return value


class BoundaryGeometry(BaseModel):
    """A boundary polygon keyed by a Census GEOID.

    Kept out of the attribute models so attribute queries stay cheap: a ranked
    answer needs 529 rows and no geometry, a choropleth needs the geometry once
    and then never again.
    """

    model_config = ConfigDict(extra="forbid")

    geoid: str
    geometry: dict[str, Any] = Field(description="GeoJSON Polygon or MultiPolygon.")

    @field_validator("geometry")
    @classmethod
    def _looks_like_geojson(cls, value: dict[str, Any]) -> dict[str, Any]:
        kind = value.get("type")
        if kind not in ("Polygon", "MultiPolygon"):
            raise ValueError(f"expected a Polygon or MultiPolygon geometry, got {kind!r}")
        return value


class MunicipalGeometry(BoundaryGeometry):
    """A municipality's boundary. Stored at reduced precision, see
    ``tiger.fetch_geometries``."""

    geoid: str = Field(min_length=10, max_length=10)


class CountyGeometry(BoundaryGeometry):
    """A county's boundary.

    A separate model rather than a loosened MunicipalGeometry: the GEOID length
    is what distinguishes the two units, and relaxing it would let a county id
    reach a municipality-keyed join unnoticed.
    """

    geoid: str = Field(min_length=5, max_length=5)


class NameMatch(BaseModel):
    """The outcome of resolving one free-text town name.

    A miss is a first-class result, not an exception. "We could not resolve
    this name" and "this town has no coverage" are different findings, and the
    query layer has to be able to tell a user which one it is holding.
    """

    model_config = ConfigDict(extra="forbid")

    query: str = Field(description="The name as it was asked for.")
    geoid: str | None = None
    resolved_name: str | None = None
    outcome: Literal["exact", "normalized", "ambiguous", "not_found"]
    candidates: list[str] = Field(
        default_factory=list,
        description="Competing GEOIDs when the outcome is ambiguous.",
    )
    note: str | None = Field(
        default=None, description="Why this did not resolve cleanly, when it did not."
    )

    @property
    def resolved(self) -> bool:
        return self.geoid is not None
