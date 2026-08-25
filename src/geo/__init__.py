"""Municipal geography: the join key every other layer resolves to.

Layer A records coverage as town *names*, because that is what an outlet's own
pages say. Nothing is mappable until those names resolve to the ten-digit
Census county-subdivision GEOID, which is what this package provides.

Three pieces, deliberately separate:

* ``tiger`` fetches Maine's county subdivisions from the Census TIGERweb REST
  service. Deterministic, no language model, re-runnable.
* ``gazetteer`` resolves a free-text town name to a GEOID, and refuses to guess
  when a name is genuinely ambiguous.
* ``store`` persists both to disk so a query never waits on a network fetch.

The unit is the county subdivision rather than the incorporated place. In Maine
those differ in ways that matter: unorganized territory has no place record at
all, and it is roughly half the state's land area.
"""

from src.geo.gazetteer import Gazetteer, NameMatch
from src.geo.schemas import Municipality
from src.geo.store import GeoStore

__all__ = ["Gazetteer", "GeoStore", "Municipality", "NameMatch"]
