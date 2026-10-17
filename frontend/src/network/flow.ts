/**
 * Flow view: where coverage is produced -> where it is about.
 *
 * Two units. By county, the left column is the county an outlet is based in
 * and the right the county a story is about. By town, the same at town level:
 * the newsroom's home town on the left, the subject town on the right. The
 * outlets can sit between, in either unit.
 *
 * A flow's width counts stories, each once: a story about a place flows from
 * the newsroom that published it first, the rule the News map's "published
 * from" view uses. So every place on the right totals its count in the graph
 * and on the maps, under the same filters, and a story about Bangor and Brewer
 * is one Penobscot story in county mode, not two. Built from the graph's own
 * links, so every filter on the left applies exactly as it does there.
 *
 * Town mode draws only the busiest towns and merges the rest into one "Other
 * towns" node. Every town still counts toward totals and the ranking, so
 * merging changes the picture's legibility, never its numbers.
 *
 * The ranking is the research output: of the coverage a place received, how
 * much came from newsrooms based there, from statewide outlets elsewhere, and
 * from other places' local papers.
 */

import type { NetworkData } from "../api/types";
import { type BuiltGraph, NODE_COLOURS, type NetworkControls, buildGraph } from "./graph";

/** Link colours: the same three validated slots as the graph. */
export const FLOW_COLOURS = {
  inCounty: NODE_COLOURS.place,
  statewide: NODE_COLOURS.statewide,
  local: NODE_COLOURS.local,
  county: "#9aa1ab",
} as const;

export interface FlowNode {
  id: string;
  label: string;
  depth: number;
  colour: string;
  /** Distinct stories behind the node; a story about two places flows to both. */
  stories: number;
}

export interface FlowLink {
  source: string;
  target: string;
  value: number;
  colour: string;
  inCounty: boolean;
}

/** Where one place's coverage came from. ("County" fields hold the unit.) */
export interface CountyShare {
  geoid: string;
  name: string;
  total: number;
  /** From newsrooms based in this place itself. */
  inCounty: number;
  statewide: number;
  otherLocal: number;
  /** Town mode: from newsrooms anywhere in the town's county, home town included. */
  sameCounty: number;
}

export interface BuiltFlow {
  nodes: FlowNode[];
  links: FlowLink[];
  counties: CountyShare[];
  /** Distinct stories the flow covers, before hiding home flows or merged towns. */
  total: number;
  /** Town mode: how many towns were merged into "Other towns". */
  merged: number;
}

const UNKNOWN = "unknown";
const OTHER = "other";

function shortCounty(name: string): string {
  return name.replace(/ County$/, "");
}

export function buildFlow(
  data: NetworkData,
  controls: NetworkControls,
  countyNames: Record<string, string>,
  graph: BuiltGraph = buildGraph(data, controls),
): BuiltFlow {
  const unit = controls.flow.unit;
  const outlets = new Map(data.outlets.map((o) => [o.id, o]));
  const placeById = new Map(data.places.map((p) => [p.id, p]));
  const places = new Map(data.places.map((p) => [p.geoid, p]));
  const countyByName = new Map(
    Object.entries(countyNames).map(([geoid, name]) => [shortCounty(name), geoid]),
  );

  const homeCounty = (outletId: string) => {
    const county = outlets.get(outletId)?.home_county;
    return (county && countyByName.get(county)) || UNKNOWN;
  };
  const home = (outletId: string) =>
    unit === "town" ? (outlets.get(outletId)?.home_geoid ?? UNKNOWN) : homeCounty(outletId);
  const countyOf = (key: string) => (unit === "town" ? key.slice(0, 5) : key);
  const label = (key: string) => {
    if (key === UNKNOWN) return "Home not recorded";
    if (unit === "county") return shortCounty(countyNames[key] ?? key);
    return places.get(key)?.name ?? key;
  };

  // Each story about each subject, with the outlets in view that cover it
  // there: the graph's links, so every filter already applies.
  const candidates = new Map<string, Set<string>>();
  for (const link of graph.links) {
    const place = placeById.get(link.target);
    if (!place) continue;
    // Town mode is towns only; county-wide stories have no town to land on.
    if (unit === "town" && place.kind !== "town") continue;
    const subject = unit === "town" ? place.geoid : place.county_geoid;
    for (const group of link.groups) {
      const key = `${group}\u0000${subject}`;
      const set = candidates.get(key) ?? new Set<string>();
      set.add(link.source);
      candidates.set(key, set);
    }
  }

  // Credit each (story, subject) to the outlet that published the story first.
  const order = data.story_outlets ?? [];
  const firstOf = (group: number, among: Set<string>) => {
    for (const index of order[group] ?? []) {
      const id = data.outlets[index]?.id;
      if (id && among.has(id)) return id;
    }
    return [...among].sort()[0];
  };
  const perOutlet = new Map<string, Map<string, Set<number>>>();
  // Every story the flow covers, before the display-only options below: the
  // header total, which hiding home flows or merged towns does not change.
  const covered = new Set<number>();
  for (const [key, among] of candidates) {
    const [groupText, subject] = key.split("\u0000");
    const group = Number(groupText);
    covered.add(group);
    const outletId = firstOf(group, among);
    const row = perOutlet.get(outletId) ?? new Map<string, Set<number>>();
    const set = row.get(subject) ?? new Set<number>();
    set.add(group);
    row.set(subject, set);
    perOutlet.set(outletId, row);
  }

  // Ranking: every flow, before the display-only options below.
  const shares = new Map<string, CountyShare>();
  for (const [outletId, row] of perOutlet) {
    const outlet = outlets.get(outletId)!;
    const origin = home(outletId);
    const originCounty = homeCounty(outletId);
    for (const [subject, groups] of row) {
      const value = groups.size;
      const share = shares.get(subject) ?? {
        geoid: subject,
        name: label(subject),
        total: 0,
        inCounty: 0,
        statewide: 0,
        otherLocal: 0,
        sameCounty: 0,
      };
      share.total += value;
      if (origin === subject) share.inCounty += value;
      else if (outlet.reach === "statewide") share.statewide += value;
      else share.otherLocal += value;
      if (originCounty === countyOf(subject)) share.sameCounty += value;
      shares.set(subject, share);
    }
  }

  // Town mode: the busiest towns get nodes, the rest merge into one.
  let shown: Set<string> | null = null;
  let merged = 0;
  if (unit === "town") {
    const ranked = [...shares.values()].sort((a, b) => b.total - a.total);
    shown = new Set(ranked.slice(0, controls.flow.topTowns).map((s) => s.geoid));
    merged = Math.max(0, ranked.length - shown.size);
  }

  const { outletsColumn, crossCountyOnly } = controls.flow;
  const linkTotals = new Map<string, FlowLink>();
  const nodeStories = new Map<string, Set<number>>();
  const addLink = (
    source: string,
    target: string,
    groups: Set<number>,
    colour: string,
    inCounty: boolean,
  ) => {
    const key = `${source}\u0000${target}\u0000${colour}`;
    const existing = linkTotals.get(key);
    if (existing) existing.value += groups.size;
    else linkTotals.set(key, { source, target, value: groups.size, colour, inCounty });
    for (const id of [source, target]) {
      const set = nodeStories.get(id) ?? new Set<number>();
      for (const group of groups) set.add(group);
      nodeStories.set(id, set);
    }
  };

  for (const [outletId, row] of perOutlet) {
    const outlet = outlets.get(outletId)!;
    const origin = home(outletId);
    for (const [subject, groups] of row) {
      const atHome = origin === subject;
      if (crossCountyOnly && atHome) continue;
      const merge = shown !== null && !shown.has(subject);
      if (merge && !controls.flow.showOther) continue;
      const target = merge ? OTHER : subject;
      const reachColour =
        outlet.reach === "statewide" ? FLOW_COLOURS.statewide : FLOW_COLOURS.local;
      const colour = outletsColumn ? reachColour : atHome ? FLOW_COLOURS.inCounty : reachColour;
      if (outletsColumn) {
        addLink(`from:${origin}`, outletId, groups, colour, atHome);
        addLink(outletId, `to:${target}`, groups, colour, atHome);
      } else {
        addLink(`from:${origin}`, `to:${target}`, groups, colour, atHome);
      }
    }
  }

  // The link minimum already applied in the graph; applying it again to the
  // merged flows would drop stories the other views count.
  const links = [...linkTotals.values()];
  const used = new Set(links.flatMap((l) => [l.source, l.target]));
  const nodes: FlowNode[] = [...used].map((id) => {
    const stories = nodeStories.get(id)?.size ?? 0;
    if (id.startsWith("from:")) {
      return { id, label: label(id.slice(5)), depth: 0, colour: FLOW_COLOURS.county, stories };
    }
    if (id.startsWith("to:")) {
      const key = id.slice(3);
      return {
        id,
        label: key === OTHER ? `Other ${merged} towns` : label(key),
        depth: outletsColumn ? 2 : 1,
        colour: FLOW_COLOURS.county,
        stories,
      };
    }
    const outlet = outlets.get(id)!;
    return {
      id,
      label: outlet.domain,
      depth: 1,
      colour: outlet.reach === "statewide" ? FLOW_COLOURS.statewide : FLOW_COLOURS.local,
      stories,
    };
  });

  // Counties: most reliant on outside newsrooms first. Towns: busiest first,
  // since nearly every town has no newsroom and would tie at 0% home.
  const counties = [...shares.values()].sort((a, b) =>
    unit === "county"
      ? a.inCounty / a.total - b.inCounty / b.total || b.total - a.total
      : b.total - a.total,
  );
  return { nodes, links, counties, total: covered.size, merged };
}
