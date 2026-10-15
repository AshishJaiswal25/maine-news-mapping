"""Resident population for every Maine county subdivision.

The desert map's headline is how many people live in places without local
news, so it needs a population per GEOID. TIGERweb's layer returns null
population, and the ACS API now refuses requests without a key, so this reads
the Census Bureau's Population Estimates Program subcounty file instead: a
static CSV, no key, and a year newer than the 5-year ACS.

Deterministic, no language model, re-runnable. Stored in its own file
(``population.json``) rather than added to ``municipalities.json``, because
that file is read by a strict schema on already-deployed servers, and because
an estimate vintage changes on a different schedule from the boundaries.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any

from src.utils.config import MAINE_STATE_FIPS
from src.utils.logger import get_logger

log = get_logger(__name__)

DEFAULT_VINTAGE = 2024
SOURCE_URL = (
    "https://www2.census.gov/programs-surveys/popest/datasets/"
    "2020-{vintage}/cities/totals/sub-est{vintage}_{state}.csv"
)
# Summary level 061: county subdivision, the same unit as the boundary set.
COUNTY_SUBDIVISION = "061"


class PopulationError(RuntimeError):
    """Raised when the estimates file cannot be fetched or does not match."""


def source_url(vintage: int = DEFAULT_VINTAGE) -> str:
    return SOURCE_URL.format(vintage=vintage, state=MAINE_STATE_FIPS)


def parse(text: str, vintage: int) -> dict[str, int]:
    """GEOID -> July 1 estimate for every county subdivision in the file."""
    column = f"POPESTIMATE{vintage}"
    rows = csv.DictReader(io.StringIO(text))
    if rows.fieldnames is None or column not in rows.fieldnames:
        raise PopulationError(f"estimates file has no {column} column")
    return {
        f"{row['STATE']}{row['COUNTY']}{row['COUSUB']}": int(row[column])
        for row in rows
        if row["SUMLEV"] == COUNTY_SUBDIVISION
    }


def fetch(vintage: int = DEFAULT_VINTAGE) -> dict[str, Any]:
    """The population payload written to ``population.json``."""
    import httpx2

    url = source_url(vintage)
    try:
        response = httpx2.get(url, timeout=60.0, follow_redirects=True)
        response.raise_for_status()
    except Exception as exc:
        raise PopulationError(f"could not fetch {url}: {exc}") from exc
    # The Bureau publishes these files in Latin-1, for names such as "Ste."
    population = parse(response.content.decode("latin-1"), vintage)
    log.info("population.fetched", vintage=vintage, places=len(population))
    return {
        "source": url,
        "estimate": f"Census Population Estimates, July 1, {vintage}",
        "vintage": vintage,
        "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "population": population,
    }
