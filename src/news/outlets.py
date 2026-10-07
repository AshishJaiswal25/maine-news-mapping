"""Where each Media Cloud outlet publishes from.

The "published from" view puts every story at its outlet's home town, so this
table is the whole of that view's geography. It is reference data, not model
output: a home town is a fact about a newsroom, and a model guessing it would
put an invented point on the map with nothing to say it was guessed.

``verified`` separates the two kinds of row honestly. ``True`` means the
newsroom's town is well established (the Bangor Daily News is in Bangor).
``False`` means a best reading that a person still needs to confirm - typically
a broadcaster with studios in more than one place, or a chain site that serves
several mastheads. Unverified rows are mapped, and the API reports them, so a
reviewer can see exactly which points to check.

``reach`` records whether an outlet covers the state or a locality. It does not
change where a story is published from; it tells a reader that the Press
Herald's home in Portland says little about what any given story is about.

``maine=False`` marks the out-of-state papers Media Cloud files in its Maine
collection because they cover border towns. Ingest skips them: counting them
would put New Hampshire municipal news on a Maine map.

Seeded from the outlet table in the maine-pulse project, which recorded home
counties; towns were added here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Reach = Literal["statewide", "local"]


@dataclass(frozen=True)
class Outlet:
    domain: str
    home_town: str | None
    home_county: str | None
    reach: Reach
    verified: bool
    maine: bool = True


def _o(
    domain: str,
    town: str | None,
    county: str | None,
    reach: Reach = "local",
    verified: bool = True,
    maine: bool = True,
) -> Outlet:
    return Outlet(domain, town, county, reach, verified, maine)


OUTLETS: tuple[Outlet, ...] = (
    # Statewide reach.
    _o("bangordailynews.com", "Bangor", "Penobscot", "statewide"),
    _o("pressherald.com", "Portland", "Cumberland", "statewide"),
    # Masthead Maine's combined Kennebec Journal (Augusta) / Morning Sentinel
    # (Waterville) site.
    _o("centralmaine.com", "Augusta", "Kennebec", "statewide", verified=False),
    # WCSH Portland and WLBZ Bangor share this site.
    _o("newscentermaine.com", "Portland", "Cumberland", "statewide", verified=False),
    _o("wmtw.com", "Portland", "Cumberland", "statewide", verified=False),
    _o("wgme.com", "Portland", "Cumberland", "statewide"),
    _o("mpbn.net", "Lewiston", "Androscoggin", "statewide", verified=False),
    _o("mainepublic.org", "Lewiston", "Androscoggin", "statewide", verified=False),
    _o("mainebiz.biz", "Portland", "Cumberland", "statewide"),
    _o("mainetoday.com", "Portland", "Cumberland", "statewide", verified=False),
    _o("downeast.com", "Rockport", "Knox", "statewide"),
    _o("maineinsights.com", None, None, "statewide", verified=False),
    _o("thedailyme.com", None, None, "statewide", verified=False),
    _o("rollingthunderexpress.com", None, None, "statewide", verified=False),
    _o("thenotes.org", None, None, "statewide", verified=False),
    # Androscoggin
    _o("sunjournal.com", "Lewiston", "Androscoggin"),
    _o("twincitytimes.com", "Lewiston", "Androscoggin", verified=False),
    _o("thebatesstudent.com", "Lewiston", "Androscoggin"),
    # Aroostook
    _o("wagmtv.com", "Presque Isle", "Aroostook"),
    _o("thecounty.me", "Presque Isle", "Aroostook", verified=False),
    _o("sjvalley-times.com", "Madawaska", "Aroostook"),
    # Cumberland
    _o("theforecaster.net", "Falmouth", "Cumberland", verified=False),
    _o("keepmecurrent.com", "South Portland", "Cumberland", verified=False),
    _o("gorhamtimes.com", "Gorham", "Cumberland"),
    _o("capecourier.com", "Cape Elizabeth", "Cumberland"),
    _o("harpswellanchor.com", "Harpswell", "Cumberland"),
    _o("bridgton.com", "Bridgton", "Cumberland"),
    _o("bowdoinorient.com", "Brunswick", "Cumberland"),
    _o("usmfreepress.org", "Portland", "Cumberland"),
    _o("timesrecord.com", "Brunswick", "Cumberland"),
    _o("wgan.com", "Portland", "Cumberland", verified=False),
    _o("fox23maine.com", "Portland", "Cumberland", verified=False),
    # Franklin
    _o("dailybulldog.com", "Farmington", "Franklin"),
    _o("theirregular.com", "Kingfield", "Franklin"),
    # Hancock
    _o("mdislander.com", "Bar Harbor", "Hancock"),
    _o("castinepatriot.com", "Castine", "Hancock"),
    _o("islandadvantages.com", "Stonington", "Hancock"),
    _o("penobscotbaypress.com", "Stonington", "Hancock"),
    _o("weeklypacket.com", "Blue Hill", "Hancock"),
    # Kennebec
    _o("onlinesentinel.com", "Waterville", "Kennebec"),
    _o("townline.org", "China", "Kennebec"),
    _o("thecolbyecho.com", "Waterville", "Kennebec"),
    # Knox
    _o("freepressonline.com", "Rockland", "Knox"),
    # Tagged US-WA in Media Cloud's directory, which is wrong: this is the
    # Courier-Gazette / Camden Herald group.
    _o("villagesoup.com", "Rockland", "Knox", verified=False),
    # Lincoln
    _o("lcnme.com", "Newcastle", "Lincoln"),
    _o("boothbayregister.com", "Boothbay Harbor", "Lincoln"),
    _o("wiscassetnewspaper.com", "Wiscasset", "Lincoln"),
    # Oxford
    _o("advertiserdemocrat.com", "Norway", "Oxford"),
    _o("bethelcitizen.com", "Bethel", "Oxford"),
    _o("rumfordfallstimes.com", "Rumford", "Oxford"),
    # Penobscot
    _o("wabi.tv", "Bangor", "Penobscot"),
    _o("foxbangor.com", "Bangor", "Penobscot"),
    _o("themaineedge.com", "Bangor", "Penobscot"),
    _o("q961.com", "Bangor", "Penobscot"),
    _o("1019therock.com", "Bangor", "Penobscot"),
    _o("mainecampus.com", "Orono", "Penobscot"),
    _o("easterngazette.com", "Dexter", "Penobscot"),
    # Qualified: Maine also has a Lincoln plantation, and a Lincoln County.
    _o("lincnews.com", "Lincoln, Penobscot", "Penobscot"),
    _o("magic-city-news.com", "Millinocket", "Penobscot"),
    # Sagadahoc
    _o("coastaljournal.com", "Bath", "Sagadahoc"),
    # Washington
    _o("quoddytides.com", "Eastport", "Washington"),
    _o("machiasnews.com", "Machias", "Washington"),
    _o("thecalaisadvertiser.com", "Calais", "Washington"),
    # York
    _o("journaltribune.com", "Biddeford", "York"),
    _o("mainelymediallc.com", None, "York", verified=False),
    _o("theweeklysentinel.com", "Wells", "York", verified=False),
    _o("waterbororeporter.com", "Waterboro", "York"),
    # In the Maine collection, but not Maine outlets.
    _o("conwaydailysun.com", "Conway, NH", None, "local", maine=False),
    _o("fosters.com", "Dover, NH", None, "local", maine=False),
)

OUTLET_BY_DOMAIN: dict[str, Outlet] = {outlet.domain: outlet for outlet in OUTLETS}


def normalize_domain(domain: str | None) -> str:
    """``www.PressHerald.com`` -> ``pressherald.com``."""
    text = (domain or "").strip().lower()
    return text[4:] if text.startswith("www.") else text


def outlet_for(domain: str | None) -> Outlet | None:
    """The reference row for a domain, or None for an outlet we have not catalogued."""
    return OUTLET_BY_DOMAIN.get(normalize_domain(domain))


def is_maine_outlet(domain: str | None) -> bool:
    """False only for outlets known to be out of state.

    An uncatalogued domain is kept: it is in Media Cloud's Maine collection, and
    dropping it silently would hide a source rather than flag it. It simply has
    no home town until someone adds a row here.
    """
    outlet = outlet_for(domain)
    return outlet is None or outlet.maine
