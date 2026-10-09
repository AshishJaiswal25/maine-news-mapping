/**
 * Flow view: where coverage is produced -> where it is about.
 *
 * Two units. By county, the left column is the county an outlet is based in
 * and the right the county a story is about. By town, the same at town level:
 * the newsroom's home town on the left, the subject town on the right. The
 * outlets can sit between, in either unit.
 *
 * A flow's width counts outlet-stories: a story run by three outlets is three
 * flows, because three newsrooms published it - the same rule as "published
 * from". Town counts come straight from per-town links; county counts come
 * from the API's per-county links, never from summing towns, which would
 * count a story about Bangor and Brewer twice.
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
import {
  NODE_COLOURS,
  type NetworkControls,
  outletAllowed,
  placeAllowed,
  topicAllowed,
} from "./graph";

/** Link colours: the same three validated slots as the graph. */
export const FLOW_COLOURS = {
  inCounty: NODE_COLOURS.place,
  statewide: NODE_COLOURS.statewide,
  local: NODE_COLOURS.local,
  county: "#8f8e88",
} as const;

export interface FlowNode {
  id: string;
  label: string;
  depth: number;
  colour: string;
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
): BuiltFlow {
  const unit = controls.flow.unit;
  const outlets = new Map(data.outlets.map((o) => [o.id, o]));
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

  // outlet -> subject -> stories, after the shared filters.
  const perOutlet = new Map<string, Map<string, number>>();
  const add = (outletId: string, subject: string, stories: number) => {
    const row = perOutlet.get(outletId) ?? new Map<string, number>();
    row.set(subject, (row.get(subject) ?? 0) + stories);
    perOutlet.set(outletId, row);
  };
  const keep = (
    role: string,
    scope: keyof NetworkControls["links"]["scopes"],
    topic: string,
    id: string,
  ) => {
    if (role === "mentioned" && !controls.links.mentions) return false;
    if (!controls.links.scopes[scope]) return false;
    if (!topicAllowed(topic, controls)) return false;
    const outlet = outlets.get(id);
    return Boolean(outlet && outletAllowed(outlet, controls));
  };

  if (unit === "county") {
    for (const link of data.county_links) {
      if (!keep(link.role, link.scope, link.topic, link.source)) continue;
      if (controls.counties.length > 0 && !controls.counties.includes(link.county_geoid)) continue;
      add(link.source, link.county_geoid, link.stories);
    }
  } else {
    for (const link of data.links) {
      if (!keep(link.role, link.scope, link.topic, link.source)) continue;
      const place = places.get(link.target.slice(2));
      // Town mode is towns only; county-wide stories have no town to land on.
      if (!place || place.kind !== "town" || !placeAllowed(place, controls)) continue;
      add(link.source, place.geoid, link.stories);
    }
  }

  // Ranking: every flow, before the display-only options below.
  const shares = new Map<string, CountyShare>();
  for (const [outletId, row] of perOutlet) {
    const outlet = outlets.get(outletId)!;
    const origin = home(outletId);
    const originCounty = homeCounty(outletId);
    for (const [subject, value] of row) {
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
  const addLink = (
    source: string,
    target: string,
    value: number,
    colour: string,
    inCounty: boolean,
  ) => {
    const key = `${source}\u0000${target}\u0000${colour}`;
    const existing = linkTotals.get(key);
    if (existing) existing.value += value;
    else linkTotals.set(key, { source, target, value, colour, inCounty });
  };

  for (const [outletId, row] of perOutlet) {
    const outlet = outlets.get(outletId)!;
    const origin = home(outletId);
    for (const [subject, value] of row) {
      const atHome = origin === subject;
      if (crossCountyOnly && atHome) continue;
      const merge = shown !== null && !shown.has(subject);
      if (merge && !controls.flow.showOther) continue;
      const target = merge ? OTHER : subject;
      const reachColour =
        outlet.reach === "statewide" ? FLOW_COLOURS.statewide : FLOW_COLOURS.local;
      const colour = outletsColumn ? reachColour : atHome ? FLOW_COLOURS.inCounty : reachColour;
      if (outletsColumn) {
        addLink(`from:${origin}`, outletId, value, colour, atHome);
        addLink(outletId, `to:${target}`, value, colour, atHome);
      } else {
        addLink(`from:${origin}`, `to:${target}`, value, colour, atHome);
      }
    }
  }

  const links = [...linkTotals.values()].filter((l) => l.value >= controls.links.minStories);
  const used = new Set(links.flatMap((l) => [l.source, l.target]));
  const nodes: FlowNode[] = [...used].map((id) => {
    if (id.startsWith("from:")) {
      return { id, label: label(id.slice(5)), depth: 0, colour: FLOW_COLOURS.county };
    }
    if (id.startsWith("to:")) {
      const key = id.slice(3);
      return {
        id,
        label: key === OTHER ? `Other ${merged} towns` : label(key),
        depth: outletsColumn ? 2 : 1,
        colour: FLOW_COLOURS.county,
      };
    }
    const outlet = outlets.get(id)!;
    return {
      id,
      label: outlet.domain,
      depth: 1,
      colour: outlet.reach === "statewide" ? FLOW_COLOURS.statewide : FLOW_COLOURS.local,
    };
  });

  // Counties: most reliant on outside newsrooms first. Towns: busiest first,
  // since nearly every town has no newsroom and would tie at 0% home.
  const counties = [...shares.values()].sort((a, b) =>
    unit === "county"
      ? a.inCounty / a.total - b.inCounty / b.total || b.total - a.total
      : b.total - a.total,
  );
  return {
    nodes,
    links,
    counties,
    total: counties.reduce((sum, c) => sum + c.total, 0),
    merged,
  };
}
