"""On-disk cache for the municipal boundary set.

A query must never wait on a Census fetch, and a published number must be
traceable to a specific TIGER vintage. Both fall out of writing the boundary
set to disk once, with a manifest recording where it came from.

Three files, because they have different lifetimes and sizes:

* ``manifest.json``      - provenance: vintage, fetch time, counts, tolerance.
* ``municipalities.json`` - 529 attribute rows, small, read on every query.
* ``boundaries.geojson``  - simplified geometry, ~350 KB, read only when a map
  is actually drawn.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.geo.schemas import County, CountyGeometry, MunicipalGeometry, Municipality
from src.utils.config import REPO_ROOT
from src.utils.logger import get_logger

log = get_logger(__name__)

DEFAULT_GEO_DIR = REPO_ROOT / "data" / "geo"

MANIFEST_FILE = "manifest.json"
MUNICIPALITIES_FILE = "municipalities.json"
BOUNDARIES_FILE = "boundaries.geojson"
COUNTIES_FILE = "counties.json"
COUNTY_BOUNDARIES_FILE = "county_boundaries.geojson"
POPULATION_FILE = "population.json"
DISTRICTS_FILE = "districts.json"


class GeoManifest(BaseModel):
    """Provenance for one ingestion of the boundary set."""

    model_config = ConfigDict(extra="forbid")

    vintage: str = Field(description='TIGER vintage used, or "current".')
    fetched_at: datetime
    municipality_count: int = Field(ge=0)
    geometry_count: int = Field(ge=0)
    # Optional so a manifest written before counties existed still validates.
    county_count: int = Field(default=0, ge=0)
    simplify_offset: float = Field(ge=0.0)
    source: str


class GeoNotIngestedError(RuntimeError):
    """Raised when the boundary set is read before it has been fetched.

    Carries the remedy, because this is the first error a new contributor hits
    and "file not found" on its own does not say what to do about it.
    """

    def __init__(self, path: Path) -> None:
        super().__init__(
            f"No municipal boundary set at {path}. Run:  python main.py geo fetch\n"
            "Until then no town name can be resolved to a GEOID and nothing is mappable."
        )


class GeoStore:
    """Reads and writes the boundary set."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or DEFAULT_GEO_DIR

    @property
    def manifest_path(self) -> Path:
        return self.directory / MANIFEST_FILE

    @property
    def municipalities_path(self) -> Path:
        return self.directory / MUNICIPALITIES_FILE

    @property
    def boundaries_path(self) -> Path:
        return self.directory / BOUNDARIES_FILE

    @property
    def counties_path(self) -> Path:
        return self.directory / COUNTIES_FILE

    @property
    def county_boundaries_path(self) -> Path:
        return self.directory / COUNTY_BOUNDARIES_FILE

    @property
    def population_path(self) -> Path:
        return self.directory / POPULATION_FILE

    @property
    def districts_path(self) -> Path:
        return self.directory / DISTRICTS_FILE

    def district_boundaries_path(self, chamber: str) -> Path:
        """``house_boundaries.geojson`` or ``senate_boundaries.geojson``."""
        return self.directory / f"{chamber}_boundaries.geojson"

    def write_districts(
        self, payload: dict[str, Any], boundaries: dict[str, dict[str, Any]]
    ) -> None:
        """The crosswalk and each chamber's map boundaries, written together."""
        self.directory.mkdir(parents=True, exist_ok=True)
        for chamber, collection in boundaries.items():
            self.district_boundaries_path(chamber).write_text(
                json.dumps(collection, separators=(",", ":")), encoding="utf-8"
            )
        self.districts_path.write_text(json.dumps(payload, indent=1), encoding="utf-8")

    def read_districts(self) -> dict[str, Any] | None:
        """The legislative district crosswalk, or None before ``geo districts`` has run.

        Optional, as population is: every view works without districts, and the
        map simply offers no district option.
        """
        if not self.districts_path.exists():
            return None
        payload: dict[str, Any] = json.loads(self.districts_path.read_text(encoding="utf-8"))
        return payload

    def write_population(self, payload: dict[str, Any]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        self.population_path.write_text(json.dumps(payload, indent=1), encoding="utf-8")

    def read_population(self) -> dict[str, Any] | None:
        """The population payload, or None before ``geo population`` has run.

        Optional rather than an error: every view but the desert headline works
        without it, and that one says population is missing instead of failing.
        """
        if not self.population_path.exists():
            return None
        payload: dict[str, Any] = json.loads(self.population_path.read_text(encoding="utf-8"))
        return payload

    def has_counties(self) -> bool:
        """Whether the coarser unit is available.

        Separate from :meth:`is_ingested` so an older ingestion without
        counties still reports the town level as usable rather than failing
        wholesale.
        """
        return self.counties_path.exists() and self.county_boundaries_path.exists()

    def is_ingested(self) -> bool:
        return self.manifest_path.exists() and self.municipalities_path.exists()

    def write(
        self,
        municipalities: list[Municipality],
        geometries: list[MunicipalGeometry],
        *,
        vintage: str,
        simplify_offset: float,
        source: str,
        counties: list[County] | None = None,
        county_geometries: list[CountyGeometry] | None = None,
    ) -> GeoManifest:
        """Write the boundary set and its manifest.

        Writes are whole-file rather than incremental. The set is small, and a
        half-written boundary file is far more dangerous than a re-fetch.
        """
        self.directory.mkdir(parents=True, exist_ok=True)

        self.municipalities_path.write_text(
            json.dumps(
                [m.model_dump(mode="json") for m in sorted(municipalities, key=lambda m: m.geoid)],
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )

        feature_collection = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": geometry.geoid,
                    "properties": {"geoid": geometry.geoid},
                    "geometry": geometry.geometry,
                }
                for geometry in sorted(geometries, key=lambda g: g.geoid)
            ],
        }
        self.boundaries_path.write_text(
            json.dumps(feature_collection, sort_keys=True), encoding="utf-8"
        )

        if counties is not None:
            self.counties_path.write_text(
                json.dumps(
                    [c.model_dump(mode="json") for c in sorted(counties, key=lambda c: c.geoid)],
                    indent=2,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
        if county_geometries is not None:
            self.county_boundaries_path.write_text(
                json.dumps(
                    {
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "type": "Feature",
                                "id": g.geoid,
                                "properties": {"geoid": g.geoid},
                                "geometry": g.geometry,
                            }
                            for g in sorted(county_geometries, key=lambda g: g.geoid)
                        ],
                    },
                    sort_keys=True,
                ),
                encoding="utf-8",
            )

        manifest = GeoManifest(
            vintage=vintage,
            fetched_at=datetime.now(UTC),
            municipality_count=len(municipalities),
            geometry_count=len(geometries),
            simplify_offset=simplify_offset,
            source=source,
            county_count=len(counties or []),
        )
        self.manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

        log.info(
            "geo.written",
            directory=str(self.directory),
            municipalities=len(municipalities),
            geometries=len(geometries),
            vintage=vintage,
        )
        return manifest

    def read_manifest(self) -> GeoManifest:
        if not self.manifest_path.exists():
            raise GeoNotIngestedError(self.manifest_path)
        return GeoManifest.model_validate_json(self.manifest_path.read_text(encoding="utf-8"))

    def read_municipalities(self) -> list[Municipality]:
        if not self.municipalities_path.exists():
            raise GeoNotIngestedError(self.municipalities_path)
        rows: list[dict[str, Any]] = json.loads(
            self.municipalities_path.read_text(encoding="utf-8")
        )
        return [Municipality.model_validate(row) for row in rows]

    def read_boundaries(self) -> dict[str, Any]:
        """Return the boundary FeatureCollection as-is, for the map layer."""
        if not self.boundaries_path.exists():
            raise GeoNotIngestedError(self.boundaries_path)
        collection: dict[str, Any] = json.loads(self.boundaries_path.read_text(encoding="utf-8"))
        return collection

    def read_counties(self) -> list[County]:
        if not self.counties_path.exists():
            raise GeoNotIngestedError(self.counties_path)
        rows: list[dict[str, Any]] = json.loads(self.counties_path.read_text(encoding="utf-8"))
        return [County.model_validate(row) for row in rows]

    def read_county_boundaries(self) -> dict[str, Any]:
        """The county FeatureCollection, for the coarser map view."""
        if not self.county_boundaries_path.exists():
            raise GeoNotIngestedError(self.county_boundaries_path)
        collection: dict[str, Any] = json.loads(
            self.county_boundaries_path.read_text(encoding="utf-8")
        )
        return collection
