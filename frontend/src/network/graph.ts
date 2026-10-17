/**
 * Coverage network: NetworkData plus the reader's toggles -> nodes and links.
 *
 * Pure, so every toggle is testable without a canvas. The API sends the whole
 * graph once, split by tag role and story scope; everything the controls do is
 * a filter or an aggregation here, which is why no toggle ever refetches.
 *
 * Colour follows the validated three-slot rule: with every node beside every
 * other, only three categorical hues stay distinguishable in all pairs, so
 * nodes are coloured by type (statewide outlet, local outlet, place) and county
 * and topic are filters, never colours. Eleven topics could not each get a hue
 * that stays distinguishable; the topic matrix names them as columns instead.
 * "Coverage" mode swaps places to a one-hue ramp that darkens with story count,
 * validated against the light canvas.
 */

import type {
  NetworkData,
  NetworkOutlet,
  NetworkPlace,
  NetworkTopic,
  StoryScope,
} from "../api/types";

export const SCOPES: StoryScope[] = [
  "local",
  "regional",
  "statewide",
  "national",
  "not_maine",
  "unknown",
];

export const SCOPE_LABEL: Record<StoryScope, string> = {
  local: "Local",
  regional: "Regional",
  statewide: "Statewide",
  national: "National",
  not_maine: "Outside Maine",
  unknown: "Untagged",
};

export interface NetworkControls {
  outlets: { on: boolean; statewide: boolean; local: boolean; hidden: string[] };
  places: {
    on: boolean;
    towns: boolean;
    counties: boolean;
    deserts: boolean;
    unorganized: boolean;
  };
  links: { mentions: boolean; minStories: number; scopes: Record<StoryScope, boolean> };
  /** County GEOIDs to keep. Empty means every county. */
  counties: string[];
  /**
   * Topic ids to leave out, by each story's main topic. A hide-list rather
   * than a keep-list, so a topic added later is shown until someone hides it.
   */
  hiddenTopics: string[];
  look: {
    colourBy: "type" | "coverage";
    labels: "auto" | "all" | "off";
    glow: boolean;
    layout: "force" | "circular";
  };
  view: "graph" | "map" | "flow" | "topics" | "table";
  matrix: {
    /** Cells as story counts, or as each outlet's share of its own stories. */
    measure: "count" | "share";
  };
  flow: {
    unit: "county" | "town";
    outletsColumn: boolean;
    /** Hide coverage produced in the same county (or town, in town mode). */
    crossCountyOnly: boolean;
    /** Town mode: how many towns get their own node; the rest are merged. */
    topTowns: number;
    /** Town mode: draw the merged "Other towns" node. */
    showOther: boolean;
  };
}

export const DEFAULT_CONTROLS: NetworkControls = {
  outlets: { on: true, statewide: true, local: true, hidden: [] },
  places: { on: true, towns: true, counties: true, deserts: false, unorganized: true },
  links: {
    mentions: false,
    minStories: 1,
    scopes: {
      local: true,
      regional: true,
      statewide: true,
      national: false,
      not_maine: false,
      unknown: false,
    },
  },
  counties: [],
  hiddenTopics: [],
  look: { colourBy: "type", labels: "auto", glow: true, layout: "force" },
  view: "graph",
  matrix: { measure: "share" },
  flow: {
    unit: "county",
    outletsColumn: false,
    crossCountyOnly: false,
    topTowns: 25,
    showOther: true,
  },
};

/** Light-canvas colours. The first three are the all-pairs-validated slots. */
export const NODE_COLOURS = {
  statewide: "#2a78d6",
  local: "#eb6834",
  place: "#1baf7a",
  desert: "#b5b3ab",
  neutralOutlet: "#6b6a65",
} as const;

/** One hue, darker with more stories; validated as ordinal on #f4f6f8. */
export const COVERAGE_RAMP = ["#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"] as const;

export type NodeKind = "outlet" | "town" | "county" | "desert";

export interface GraphNode {
  id: string;
  name: string;
  kind: NodeKind;
  value: number;
  colour: string;
  size: number;
  county: string;
  countyGeoid: string;
  outlet?: NetworkOutlet;
  place?: NetworkPlace;
}

export interface GraphLink {
  source: string;
  target: string;
  value: number;
  /** The stories behind the link; its value is their number. */
  groups: Set<number>;
}

export interface GraphStats {
  outlets: number;
  places: number;
  deserts: number;
  links: number;
  stories: number;
}

export interface BuiltGraph {
  nodes: GraphNode[];
  links: GraphLink[];
  stats: GraphStats;
  /** The stories behind each node, as indexes into NetworkData.story_ids. */
  groupsOf: Map<string, Set<number>>;
  /** Each story's main topic. */
  topicOf: Map<number, string>;
  /** Every story in view: run by a shown outlet, about a shown place. */
  inView: Set<number>;
}

export function placeAllowed(place: NetworkPlace, controls: NetworkControls): boolean {
  const { places, counties } = controls;
  if (!places.on) return false;
  if (place.kind === "county" && !places.counties) return false;
  if (place.kind === "town" && !places.towns) return false;
  if (!places.unorganized && (place.muni_type === "unorganized" || place.muni_type === "gore")) {
    return false;
  }
  return counties.length === 0 || counties.includes(place.county_geoid);
}

export function outletAllowed(outlet: NetworkOutlet, controls: NetworkControls): boolean {
  const { outlets } = controls;
  if (!outlets.on || outlets.hidden.includes(outlet.domain)) return false;
  return outlet.reach === "statewide" ? outlets.statewide : outlets.local;
}

export function topicAllowed(topic: string, controls: NetworkControls): boolean {
  return !controls.hiddenTopics.includes(topic);
}

/** Upper bounds of up to five quantile classes over positive values. */
export function quantileBreaks(values: number[], classes = COVERAGE_RAMP.length): number[] {
  const sorted = values.filter((v) => v > 0).sort((a, b) => a - b);
  if (sorted.length === 0) return [];
  const bounds: number[] = [];
  for (let i = 1; i < classes; i++) {
    const bound = sorted[Math.min(sorted.length - 1, Math.floor((sorted.length * i) / classes))];
    if (bounds.length === 0 || bound > bounds[bounds.length - 1]) bounds.push(bound);
  }
  if (sorted[sorted.length - 1] > (bounds[bounds.length - 1] ?? 0)) {
    bounds.push(sorted[sorted.length - 1]);
  }
  return bounds;
}

export function rampFor(value: number, breaks: number[]): string {
  const index = breaks.findIndex((upper) => value <= upper);
  const slot = index === -1 ? breaks.length - 1 : index;
  return COVERAGE_RAMP[Math.max(0, Math.min(slot, COVERAGE_RAMP.length - 1))];
}

/**
 * The stories behind one link row. Payloads from before story indexes carry
 * only a count, so each such row gets ids of its own: counts then add up as
 * they used to, rather than collapsing to nothing.
 */
function rowGroups(link: { groups?: number[]; stories: number }, row: number): number[] {
  if (link.groups) return link.groups;
  return Array.from({ length: link.stories }, (_, k) => -(row * 100_000 + k + 1));
}

/**
 * Nodes and links for the filters, every count a number of distinct stories.
 *
 * A story is in view when a shown outlet ran it, its scope and main topic are
 * shown, and it is about a shown place (as main subject, or also as a mention
 * when mentions are on). Counts are the size of a set of stories, never a sum
 * of link counts: a story three outlets ran is on three links and counts once
 * at its town, and a story about two towns counts once for its outlet.
 */
export function buildGraph(data: NetworkData, controls: NetworkControls): BuiltGraph {
  const outletById = new Map(data.outlets.map((o) => [o.id, o]));
  const placeById = new Map(data.places.map((p) => [p.id, p]));

  // The filtered link rows, merged into one story set per outlet-place pair.
  const pairGroups = new Map<string, Set<number>>();
  const topicOf = new Map<number, string>();
  data.links.forEach((link, row) => {
    if (link.role === "mentioned" && !controls.links.mentions) return;
    if (!controls.links.scopes[link.scope]) return;
    if (!topicAllowed(link.topic, controls)) return;
    const outlet = outletById.get(link.source);
    const place = placeById.get(link.target);
    if (!outlet || !place) return;
    if (!outletAllowed(outlet, controls) || !placeAllowed(place, controls)) return;
    const key = `${link.source}\u0000${link.target}`;
    const set = pairGroups.get(key) ?? new Set<number>();
    for (const group of rowGroups(link, row)) {
      set.add(group);
      topicOf.set(group, link.topic);
    }
    pairGroups.set(key, set);
  });

  const links: GraphLink[] = [];
  const groupsOf = new Map<string, Set<number>>();
  const inView = new Set<number>();
  const add = (id: string, groups: Set<number>) => {
    const set = groupsOf.get(id) ?? new Set<number>();
    for (const group of groups) set.add(group);
    groupsOf.set(id, set);
  };
  for (const [key, groups] of pairGroups) {
    if (groups.size < controls.links.minStories) continue;
    const [source, target] = key.split("\u0000");
    links.push({ source, target, value: groups.size, groups });
    add(source, groups);
    add(target, groups);
    for (const group of groups) inView.add(group);
  }
  const valueOf = (id: string) => groupsOf.get(id)?.size ?? 0;

  const nodes: GraphNode[] = [];
  const regionFiltered = controls.counties.length > 0;

  for (const outlet of data.outlets) {
    if (!outletAllowed(outlet, controls)) continue;
    const value = valueOf(outlet.id);
    // Under a county filter an outlet with nothing there is noise, not signal.
    if (regionFiltered && value === 0) continue;
    nodes.push({
      id: outlet.id,
      name: outlet.domain,
      kind: "outlet",
      value,
      colour:
        controls.look.colourBy === "coverage"
          ? NODE_COLOURS.neutralOutlet
          : outlet.reach === "statewide"
            ? NODE_COLOURS.statewide
            : NODE_COLOURS.local,
      size: Math.min(64, 14 + 3.2 * Math.sqrt(value)),
      county: outlet.home_county ? `${outlet.home_county} County` : "",
      countyGeoid: "",
      outlet,
    });
  }

  const linkedPlaceValues = data.places.map((p) => valueOf(p.id)).filter((value) => value > 0);
  const breaks = quantileBreaks(linkedPlaceValues);

  for (const place of data.places) {
    if (!placeAllowed(place, controls)) continue;
    const value = valueOf(place.id);
    const desert = value === 0;
    if (desert && !(controls.places.deserts && place.kind === "town")) continue;
    nodes.push({
      id: place.id,
      name: place.name,
      kind: desert ? "desert" : place.kind,
      value,
      colour: desert
        ? NODE_COLOURS.desert
        : controls.look.colourBy === "coverage"
          ? rampFor(value, breaks)
          : NODE_COLOURS.place,
      size: desert ? 3 : Math.min(34, 4 + 2.4 * Math.sqrt(value)),
      county: place.county,
      countyGeoid: place.county_geoid,
      place,
    });
  }

  const stats: GraphStats = {
    outlets: nodes.filter((n) => n.kind === "outlet").length,
    places: nodes.filter((n) => n.kind === "town" || n.kind === "county").length,
    deserts: nodes.filter((n) => n.kind === "desert").length,
    links: links.length,
    stories: inView.size,
  };

  return { nodes, links, stats, groupsOf, topicOf, inView };
}

/** A node's stories by main topic, largest first. They add up to its value. */
export function topicCounts(graph: BuiltGraph, id: string): [string, number][] {
  const counts = new Map<string, number>();
  for (const group of graph.groupsOf.get(id) ?? []) {
    const topic = graph.topicOf.get(group) ?? "unclassified";
    counts.set(topic, (counts.get(topic) ?? 0) + 1);
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

export interface FacetCounts {
  /** Stories in view per topic, as if that topic were shown. */
  topics: Map<string, number>;
  /** Stories in view per outlet, as if that outlet were shown. */
  outlets: Map<string, number>;
}

/**
 * The numbers beside each filter choice: what that choice would show, under
 * every other filter. A topic's count ignores only the topic list; an outlet's
 * ignores only the outlet choices. So a hidden topic still says what showing
 * it would add, and every count matches the views once it is chosen.
 */
export function facetCounts(data: NetworkData, controls: NetworkControls): FacetCounts {
  const allTopics = buildGraph(data, { ...controls, hiddenTopics: [] });
  const topics = new Map<string, number>();
  for (const group of allTopics.inView) {
    const topic = allTopics.topicOf.get(group) ?? "unclassified";
    topics.set(topic, (topics.get(topic) ?? 0) + 1);
  }
  const allOutlets = buildGraph(data, {
    ...controls,
    outlets: { on: true, statewide: true, local: true, hidden: [] },
  });
  const outlets = new Map<string, number>();
  for (const outlet of data.outlets) {
    outlets.set(outlet.id, allOutlets.groupsOf.get(outlet.id)?.size ?? 0);
  }
  return { topics, outlets };
}

/** Neighbours of a node in the built graph, heaviest first. */
export function neighbours(graph: BuiltGraph, id: string): { node: GraphNode; value: number }[] {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const out: { node: GraphNode; value: number }[] = [];
  for (const link of graph.links) {
    const other = link.source === id ? link.target : link.target === id ? link.source : null;
    const node = other ? byId.get(other) : undefined;
    if (node) out.push({ node, value: link.value });
  }
  return out.sort((a, b) => b.value - a.value);
}

export interface MatrixCell {
  topic: string;
  count: number;
  /** count / the row's total over the visible topics; 0 for an empty row. */
  share: number;
}

export interface MatrixRow {
  outlet: NetworkOutlet;
  cells: MatrixCell[];
  total: number;
}

export interface MatrixColumn extends NetworkTopic {
  /** Distinct stories with this main topic in the allowed scopes, all outlets. */
  inScope: number;
}

export interface TopicMatrix {
  columns: MatrixColumn[];
  rows: MatrixRow[];
  /** Quantile bounds over the positive cells of the chosen measure. */
  breaks: number[];
}

/**
 * Outlet x topic: what each newsroom published that is in view, by each
 * story's main topic.
 *
 * Counted from the same stories as the graph and the map, so an outlet's row
 * adds up to its count everywhere else, and a column to the stories in view
 * with that topic. Every filter applies, the place and county filters
 * included: a story is in view only when it is about a place that is shown.
 */
export function buildTopicMatrix(
  data: NetworkData,
  controls: NetworkControls,
  graph: BuiltGraph = buildGraph(data, controls),
): TopicMatrix {
  const inScope = new Map<string, number>();
  for (const group of graph.inView) {
    const topic = graph.topicOf.get(group) ?? "unclassified";
    inScope.set(topic, (inScope.get(topic) ?? 0) + 1);
  }
  const columns: MatrixColumn[] = data.topics
    .filter((topic) => topicAllowed(topic.id, controls))
    .map((topic) => ({ ...topic, inScope: inScope.get(topic.id) ?? 0 }));

  const rows: MatrixRow[] = [];
  for (const outlet of data.outlets) {
    if (!outletAllowed(outlet, controls)) continue;
    const counts = new Map(topicCounts(graph, outlet.id));
    const total = [...counts.values()].reduce((a, b) => a + b, 0);
    if (total === 0) continue;
    rows.push({
      outlet,
      total,
      cells: columns.map((column) => {
        const count = counts.get(column.id) ?? 0;
        return { topic: column.id, count, share: count / total };
      }),
    });
  }
  rows.sort((a, b) => b.total - a.total || a.outlet.domain.localeCompare(b.outlet.domain));

  const measure = controls.matrix.measure;
  const values = rows.flatMap((row) => row.cells.map((cell) => cell[measure]));
  return { columns, rows, breaks: quantileBreaks(values) };
}
