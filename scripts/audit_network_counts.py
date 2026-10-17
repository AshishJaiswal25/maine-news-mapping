"""Ground truth for every count the site shows, computed from the database.

Independent of the API and of the interface's TypeScript: it walks the tags
and each story's outlets itself and counts distinct stories for a fixed set of
filter scenarios. ``frontend/src/network/audit.realdata.test.ts`` runs the
real counting code on the API's payload and compares; this script also checks
the News map (both views), the desert map and the Ask tab's news tools against
the same truth. A change that puts any count out of step fails loudly.

    scripts/audit_network_counts.sh     # needs the API on :8765
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.geo import GeoStore
from src.news.outlets import outlet_for
from src.news.store import NewsStore

MAINE_SCOPES = {"local", "regional", "statewide"}
# Names the TypeScript side maps to the same filter settings.
SCENARIOS: dict[str, dict] = {
    "default": {},
    "one_outlet": {"only_outlet": "wabi.tv"},
    "government_only": {"only_topic": "government"},
    "penobscot_only": {"counties": ["23019"]},
    "mentions_national": {"mentions": True, "scopes": MAINE_SCOPES | {"national"}},
    "min3": {"min": 3},
    "local_no_sports": {"statewide": False, "hide_topics": ["sports"]},
    # A reported case: Health and Cumberland only, then Portland's drawer.
    "health_cumberland": {"only_topic": "health", "counties": ["23005"]},
}
# Places whose story lists the audit checks, as the drawer would show them.
# Bangor, Freeport, Machias, Portland.
SAMPLE_PLACES = ("p:2301902795", "p:2300526525", "p:2302945000", "p:2300560545")


def main(out: Path) -> None:
    store = NewsStore()
    towns = {m.geoid for m in GeoStore().read_municipalities()}
    members = {g["group_id"]: {m["domain"] for m in g["members"]} for g in store.groups()}
    scope_of = {g: run["scope"] or "unknown" for g, run in store.geotag_runs().items()}
    topic_of = {g: entry["main"] for g, entry in store.story_topics().items()}
    tags = store.geotags()

    def reach(domain: str) -> str:
        outlet = outlet_for(domain)
        return outlet.reach if outlet else "local"

    truth = {}
    for name, sc in SCENARIOS.items():
        scopes = sc.get("scopes", MAINE_SCOPES)

        def outlet_ok(domain: str, sc: dict = sc) -> bool:
            if sc.get("only_outlet") and domain != sc["only_outlet"]:
                return False
            return sc.get("statewide", True) or reach(domain) != "statewide"

        def topic_ok(topic: str, sc: dict = sc) -> bool:
            if sc.get("only_topic"):
                return topic == sc["only_topic"]
            return topic not in sc.get("hide_topics", [])

        pairs: dict[tuple[str, str], set[str]] = defaultdict(set)
        for tag in tags:
            group, geoid = tag["group_id"], tag["geoid"]
            if tag["role"] == "mentioned" and not sc.get("mentions"):
                continue
            if scope_of.get(group, "unknown") not in scopes:
                continue
            if not topic_ok(topic_of.get(group) or "unclassified"):
                continue
            if len(geoid) == 10 and geoid not in towns:
                continue
            if sc.get("counties") and geoid[:5] not in sc["counties"]:
                continue
            for domain in members.get(group, ()):
                if outlet_ok(domain):
                    pairs[(domain, geoid)].add(group)

        nodes: dict[str, set[str]] = defaultdict(set)
        county_rollup: dict[str, set[str]] = defaultdict(set)
        town_rollup: dict[str, set[str]] = defaultdict(set)
        in_view: set[str] = set()
        for (domain, geoid), groups in pairs.items():
            if len(groups) < sc.get("min", 1):
                continue
            nodes[f"o:{domain}"] |= groups
            nodes[f"p:{geoid}"] |= groups
            county_rollup[geoid[:5]] |= groups
            if len(geoid) == 10:
                town_rollup[geoid] |= groups
            in_view |= groups
        topics: dict[str, int] = defaultdict(int)
        for group in in_view:
            topics[topic_of.get(group) or "unclassified"] += 1
        truth[name] = {
            "stories": len(in_view),
            "nodes": {node: len(groups) for node, groups in nodes.items()},
            "topics": topics,
            "places": {p: sorted(nodes[p]) for p in SAMPLE_PLACES if p in nodes},
            # What the flow view's right-hand column must total.
            "flow_counties": {c: len(g) for c, g in county_rollup.items()},
            "flow_towns": {c: len(g) for c, g in town_rollup.items()},
        }
        if name == "default":
            default_sets = (nodes, county_rollup, in_view)

    check_site(store, members, topic_of, default_sets)

    out.write_text(json.dumps({"scenarios": SCENARIOS, "truth": truth}, default=sorted))
    print("; ".join(f"{name} {t['stories']}" for name, t in truth.items()))


def check_site(store, members, topic_of, default_sets) -> None:
    """The News map, desert map and Ask tools against the default truth."""
    from src.geo import Gazetteer
    from src.news import deserts, query
    from src.query import news_fetches

    nodes, county_rollup, in_view = default_sets
    munis = GeoStore().read_municipalities()
    gazetteer = Gazetteer(munis)
    problems: list[str] = []

    def same(label: str, got: dict, want: dict) -> None:
        wrong = [k for k in set(got) | set(want) if (got.get(k) or 0) != (want.get(k) or 0)]
        if wrong:
            k = sorted(wrong)[0]
            problems.append(f"{label}: {len(wrong)} differ, e.g. {k} {got.get(k)} vs {want.get(k)}")

    towns = {k[2:]: len(v) for k, v in nodes.items() if k.startswith("p:") and len(k) == 12}
    outlets = {k: len(v) for k, v in nodes.items() if k.startswith("o:")}

    about = query.coverage(store, "about", municipalities=munis)
    same("News map, written about (towns)", about["town_values"], towns)
    same(
        "News map, written about (counties)",
        about["county_values"],
        {c: len(g) for c, g in county_rollup.items()},
    )

    # Published from: each story in view once, at its first publisher's home,
    # recomputed here from the copies' dates rather than taken from query.py.
    members_of = {g["group_id"]: g["members"] for g in store.groups()}
    canonical = {g["group_id"]: g["canonical"]["id"] for g in store.groups()}
    credited: dict[str, int] = defaultdict(int)
    for group in in_view:
        first = min(
            members_of[group],
            key=lambda m, g=group: (m["published_at"] or "", m["id"] != canonical[g], m["domain"]),
        )
        outlet = outlet_for(first["domain"])
        if outlet and outlet.home_town and outlet.maine:
            home = gazetteer.resolve(outlet.home_town).geoid
            if home:
                credited[home] += 1
    published = query.coverage(store, "published", municipalities=munis)
    same("News map, published from", published["town_values"], dict(credited))

    desert = deserts.deserts(store, municipalities=munis)
    same(
        "Desert map, stories per town",
        {g: p["stories"] for g, p in desert["places"].items()},
        towns,
    )
    civic: dict[str, set[str]] = defaultdict(set)
    for tag in store.geotags():
        group = tag["group_id"]
        primary_town = tag["role"] == "primary" and len(tag["geoid"]) == 10
        if primary_town and group in in_view and topic_of.get(group) in deserts.CIVIC_TOPICS:
            civic[tag["geoid"]].add(group)
    same(
        "Desert map, civic stories per town",
        {g: p["civic"] for g, p in desert["places"].items()},
        {g: len(v) for g, v in civic.items()},
    )

    shown = news_fetches.display_names(munis)
    by_name = {shown[m.geoid]: m.geoid for m in munis}
    rows, _, _ = news_fetches.news_place_ranking(
        store, order="most", limit=200, include_sparse=True
    )
    ranked = {by_name[r["place"]]: r["stories"] for r in rows}
    same("Ask, town ranking", ranked, {g: towns.get(g, 0) for g in ranked})
    rows, _, _ = news_fetches.news_outlet_topics(store)
    same("Ask, outlet totals", {f"o:{r['outlet']}": r["stories"] for r in rows}, outlets)
    for place in SAMPLE_PLACES:
        geoid = place[2:]
        listed = query.stories_for(store, geoid, "about", limit=5000)["total"]
        if listed != towns.get(geoid, 0):
            problems.append(f"Story list for {geoid}: {listed} vs {towns.get(geoid, 0)}")

    if problems:
        print("MISMATCHES:\n  " + "\n  ".join(problems))
        raise SystemExit(1)
    print("News map (both views), desert map, Ask tools and story lists: all match.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
