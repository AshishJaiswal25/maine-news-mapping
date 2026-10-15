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

export function buildGraph(data: NetworkData, controls: NetworkControls): BuiltGraph {
  const outletById = new Map(data.outlets.map((o) => [o.id, o]));
  const placeById = new Map(data.places.map((p) => [p.id, p]));

  // Aggregate role/scope-split links into one weighted link per pair.
  const pairTotals = new Map<string, number>();
  for (const link of data.links) {
    if (link.role === "mentioned" && !controls.links.mentions) continue;
    if (!controls.links.scopes[link.scope]) continue;
    if (!topicAllowed(link.topic, controls)) continue;
    const outlet = outletById.get(link.source);
    const place = placeById.get(link.target);
    if (!outlet || !place) continue;
    if (!outletAllowed(outlet, controls) || !placeAllowed(place, controls)) continue;
    const key = `${link.source}\u0000${link.target}`;
    pairTotals.set(key, (pairTotals.get(key) ?? 0) + link.stories);
  }

  const links: GraphLink[] = [];
  const weight = new Map<string, number>();
  for (const [key, value] of pairTotals) {
    if (value < controls.links.minStories) continue;
    const [source, target] = key.split("\u0000");
    links.push({ source, target, value });
    weight.set(source, (weight.get(source) ?? 0) + value);
    weight.set(target, (weight.get(target) ?? 0) + value);
  }

  const nodes: GraphNode[] = [];
  const regionFiltered = controls.counties.length > 0;

  for (const outlet of data.outlets) {
    if (!outletAllowed(outlet, controls)) continue;
    const value = weight.get(outlet.id) ?? 0;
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

  const linkedPlaceValues = data.places
    .map((p) => weight.get(p.id) ?? 0)
    .filter((value) => value > 0);
  const breaks = quantileBreaks(linkedPlaceValues);

  for (const place of data.places) {
    if (!placeAllowed(place, controls)) continue;
    const value = weight.get(place.id) ?? 0;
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
    stories: links.reduce((sum, link) => sum + link.value, 0),
  };

  return { nodes, links, stats };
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
 * Outlet x topic: what each newsroom published, by each story's main topic.
 *
 * Counted from ``outlet_topics``, never from links: a link exists per place,
 * so summing links would count a story about two towns twice. The outlet and
 * scope filters apply; the region filter does not, because these counts
 * include stories with no tagged place.
 */
export function buildTopicMatrix(data: NetworkData, controls: NetworkControls): TopicMatrix {
  const columns: MatrixColumn[] = data.topics
    .filter((topic) => topicAllowed(topic.id, controls))
    .map((topic) => ({
      ...topic,
      inScope: Object.entries(topic.by_scope).reduce(
        (sum, [scope, n]) => sum + (controls.links.scopes[scope as StoryScope] ? (n ?? 0) : 0),
        0,
      ),
    }));
  const shown = new Set(columns.map((c) => c.id));

  const counts = new Map<string, Map<string, number>>();
  for (const entry of data.outlet_topics) {
    if (!shown.has(entry.topic) || !controls.links.scopes[entry.scope]) continue;
    const row = counts.get(entry.source) ?? new Map<string, number>();
    row.set(entry.topic, (row.get(entry.topic) ?? 0) + entry.stories);
    counts.set(entry.source, row);
  }

  const rows: MatrixRow[] = [];
  for (const outlet of data.outlets) {
    if (!outletAllowed(outlet, controls)) continue;
    const row = counts.get(outlet.id);
    const total = row ? [...row.values()].reduce((a, b) => a + b, 0) : 0;
    if (total === 0) continue;
    rows.push({
      outlet,
      total,
      cells: columns.map((column) => {
        const count = row?.get(column.id) ?? 0;
        return { topic: column.id, count, share: count / total };
      }),
    });
  }
  rows.sort((a, b) => b.total - a.total || a.outlet.domain.localeCompare(b.outlet.domain));

  const measure = controls.matrix.measure;
  const values = rows.flatMap((row) => row.cells.map((cell) => cell[measure]));
  return { columns, rows, breaks: quantileBreaks(values) };
}
