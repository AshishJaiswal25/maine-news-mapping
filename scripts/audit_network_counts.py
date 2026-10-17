"""Ground truth for the Network tab's counts, computed from the database.

Independent of the API and of the interface's TypeScript: it walks the tags
and each story's outlets itself and counts distinct stories for a fixed set of
filter scenarios. ``frontend/src/network/audit.realdata.test.ts`` runs the
real counting code on the API's payload and compares, so a change that puts
any count out of step with the stories behind it fails loudly.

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
        in_view: set[str] = set()
        for (domain, geoid), groups in pairs.items():
            if len(groups) < sc.get("min", 1):
                continue
            nodes[f"o:{domain}"] |= groups
            nodes[f"p:{geoid}"] |= groups
            in_view |= groups
        topics: dict[str, int] = defaultdict(int)
        for group in in_view:
            topics[topic_of.get(group) or "unclassified"] += 1
        truth[name] = {
            "stories": len(in_view),
            "nodes": {node: len(groups) for node, groups in nodes.items()},
            "topics": topics,
            "places": {p: sorted(nodes[p]) for p in SAMPLE_PLACES if p in nodes},
        }

    out.write_text(json.dumps({"scenarios": SCENARIOS, "truth": truth}, default=sorted))
    print("; ".join(f"{name} {t['stories']}" for name, t in truth.items()))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
