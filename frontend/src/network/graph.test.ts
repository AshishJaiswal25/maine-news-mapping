import { describe, expect, it } from "vitest";

import type { NetworkData } from "../api/types";
import {
  DEFAULT_CONTROLS,
  type NetworkControls,
  NODE_COLOURS,
  buildGraph,
  buildTopicMatrix,
  facetCounts,
  neighbours,
  quantileBreaks,
  topicCounts,
} from "./graph";

const data: NetworkData = {
  window: null,
  tagged_groups: 3,
  total_groups: 3,
  caveat: "",
  topics: [],
  outlet_topics: [],
  county_links: [],
  outlets: [
    {
      id: "o:bdn",
      domain: "bdn",
      home_town: "Bangor",
      home_geoid: "2301904000",
      home_county: "Penobscot",
      reach: "statewide",
      verified: true,
      stories: 10,
      tagged_stories: 3,
    },
    {
      id: "o:weekly",
      domain: "weekly",
      home_town: "Machias",
      home_geoid: "2302945000",
      home_county: "Washington",
      reach: "local",
      verified: true,
      stories: 2,
      tagged_stories: 1,
    },
  ],
  places: [
    {
      id: "p:bangor",
      geoid: "2301904000",
      name: "Bangor city",
      kind: "town",
      county_geoid: "23019",
      county: "Penobscot County",
      muni_type: "city",
      stories: 2,
    },
    {
      id: "p:machias",
      geoid: "2302945000",
      name: "Machias town",
      kind: "town",
      county_geoid: "23029",
      county: "Washington County",
      muni_type: "town",
      stories: 1,
    },
    {
      id: "p:desert",
      geoid: "2302900009",
      name: "Quiet town",
      kind: "town",
      county_geoid: "23029",
      county: "Washington County",
      muni_type: "town",
      stories: 0,
    },
  ],
  links: [
    {
      source: "o:bdn",
      target: "p:bangor",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 2,
    },
    {
      source: "o:bdn",
      target: "p:machias",
      role: "mentioned",
      scope: "regional",
      topic: "government",
      stories: 1,
    },
    {
      source: "o:weekly",
      target: "p:machias",
      role: "primary",
      scope: "local",
      topic: "sports",
      stories: 1,
    },
    {
      source: "o:bdn",
      target: "p:bangor",
      role: "primary",
      scope: "national",
      topic: "government",
      stories: 5,
    },
  ],
};

function controls(patch: (c: NetworkControls) => void): NetworkControls {
  const copy: NetworkControls = structuredClone(DEFAULT_CONTROLS);
  patch(copy);
  return copy;
}

describe("buildGraph", () => {
  it("drops mentions and national stories by default", () => {
    const graph = buildGraph(data, DEFAULT_CONTROLS);
    const bangor = graph.links.find((l) => l.target === "p:bangor");
    expect(bangor?.value).toBe(2);
    expect(graph.links.some((l) => l.source === "o:bdn" && l.target === "p:machias")).toBe(false);
  });

  it("adds mentions under the mentions toggle", () => {
    const graph = buildGraph(
      data,
      controls((c) => (c.links.mentions = true)),
    );
    expect(graph.links.some((l) => l.source === "o:bdn" && l.target === "p:machias")).toBe(true);
  });

  it("sums scopes into one link per pair", () => {
    const graph = buildGraph(
      data,
      controls((c) => (c.links.scopes.national = true)),
    );
    expect(graph.links.filter((l) => l.target === "p:bangor")).toHaveLength(1);
    expect(graph.links.find((l) => l.target === "p:bangor")?.value).toBe(7);
  });

  it("shows news deserts only when asked, dimmed", () => {
    expect(buildGraph(data, DEFAULT_CONTROLS).nodes.some((n) => n.id === "p:desert")).toBe(false);
    const graph = buildGraph(
      data,
      controls((c) => (c.places.deserts = true)),
    );
    const desert = graph.nodes.find((n) => n.id === "p:desert");
    expect(desert?.kind).toBe("desert");
    expect(desert?.colour).toBe(NODE_COLOURS.desert);
    expect(graph.stats.deserts).toBe(1);
  });

  it("filters by county and drops outlets with nothing there", () => {
    const graph = buildGraph(
      data,
      controls((c) => (c.counties = ["23029"])),
    );
    expect(graph.nodes.map((n) => n.id).sort()).toEqual(["o:weekly", "p:machias"]);
  });

  it("hides an individual outlet and its links", () => {
    const graph = buildGraph(
      data,
      controls((c) => (c.outlets.hidden = ["bdn"])),
    );
    expect(graph.nodes.some((n) => n.id === "o:bdn")).toBe(false);
    expect(graph.links.every((l) => l.source !== "o:bdn")).toBe(true);
  });

  it("applies the minimum-stories threshold", () => {
    const graph = buildGraph(
      data,
      controls((c) => (c.links.minStories = 2)),
    );
    expect(graph.links.map((l) => l.target)).toEqual(["p:bangor"]);
  });

  it("colours by type with the three validated slots", () => {
    const graph = buildGraph(data, DEFAULT_CONTROLS);
    const colour = (id: string) => graph.nodes.find((n) => n.id === id)?.colour;
    expect(colour("o:bdn")).toBe(NODE_COLOURS.statewide);
    expect(colour("o:weekly")).toBe(NODE_COLOURS.local);
    expect(colour("p:bangor")).toBe(NODE_COLOURS.place);
  });

  it("lists neighbours heaviest first", () => {
    const graph = buildGraph(
      data,
      controls((c) => (c.links.mentions = true)),
    );
    expect(neighbours(graph, "o:bdn").map((n) => n.node.id)).toEqual(["p:bangor", "p:machias"]);
  });
});

describe("quantileBreaks", () => {
  it("is increasing, covers the maximum, and ignores zeros", () => {
    const breaks = quantileBreaks([0, 1, 1, 2, 3, 9, 40]);
    expect(breaks).toEqual([...breaks].sort((a, b) => a - b));
    expect(breaks[breaks.length - 1]).toBe(40);
    expect(quantileBreaks([0, 0])).toEqual([]);
  });
});

// One fixture where naive sums go wrong: story 0 ran in two outlets and is
// about two towns, so it sits on four links but is one story everywhere.
const syndicated: NetworkData = {
  ...data,
  places: [
    ...data.places,
    {
      id: "p:brewer",
      geoid: "2301906000",
      name: "Brewer",
      kind: "town",
      county_geoid: "23019",
      county: "Penobscot County",
      muni_type: "city",
      stories: 1,
    },
  ],
  topics: [
    { id: "government", label: "Government", short: "Government", covers: "", stories: 3, by_scope: {} },
    { id: "sports", label: "Sports", short: "Sports", covers: "", stories: 1, by_scope: {} },
    { id: "health", label: "Health", short: "Health", covers: "", stories: 1, by_scope: {} },
  ],
  story_ids: ["s0", "s1", "s2", "s3", "s4"],
  links: [
    { source: "o:bdn", target: "p:bangor", role: "primary", scope: "local", topic: "government", stories: 1, groups: [0] },
    { source: "o:bdn", target: "p:bangor", role: "primary", scope: "local", topic: "sports", stories: 1, groups: [1] },
    { source: "o:bdn", target: "p:bangor", role: "primary", scope: "national", topic: "health", stories: 1, groups: [3] },
    { source: "o:bdn", target: "p:brewer", role: "primary", scope: "local", topic: "government", stories: 1, groups: [0] },
    { source: "o:weekly", target: "p:bangor", role: "primary", scope: "local", topic: "government", stories: 1, groups: [0] },
    { source: "o:weekly", target: "p:brewer", role: "primary", scope: "local", topic: "government", stories: 1, groups: [0] },
    { source: "o:weekly", target: "p:machias", role: "primary", scope: "local", topic: "government", stories: 1, groups: [2] },
    { source: "o:bdn", target: "p:machias", role: "mentioned", scope: "regional", topic: "government", stories: 1, groups: [4] },
  ],
};

const valueOf = (graph: ReturnType<typeof buildGraph>, id: string) =>
  graph.nodes.find((n) => n.id === id)?.value ?? 0;

describe("distinct stories", () => {
  it("counts a story once at its town, however many outlets ran it", () => {
    const graph = buildGraph(syndicated, DEFAULT_CONTROLS);
    expect(valueOf(graph, "p:bangor")).toBe(2); // s0 and s1, not 3
    expect(valueOf(graph, "p:brewer")).toBe(1);
  });

  it("counts a story once for its outlet, however many towns it names", () => {
    const graph = buildGraph(syndicated, DEFAULT_CONTROLS);
    expect(valueOf(graph, "o:bdn")).toBe(2); // s0 and s1, not 3
    expect(valueOf(graph, "o:weekly")).toBe(2); // s0 and s2
    expect(graph.stats.stories).toBe(3);
  });

  it("keeps link counts per pair", () => {
    const graph = buildGraph(syndicated, DEFAULT_CONTROLS);
    const link = (s: string, t: string) =>
      graph.links.find((l) => l.source === s && l.target === t)?.value;
    expect(link("o:bdn", "p:bangor")).toBe(2);
    expect(link("o:weekly", "p:bangor")).toBe(1);
  });

  it("drops an outlet's stories from every count when it is hidden", () => {
    const graph = buildGraph(
      syndicated,
      controls((c) => (c.outlets.hidden = ["weekly"])),
    );
    expect(valueOf(graph, "p:bangor")).toBe(2); // s0 is still bdn's
    expect(valueOf(graph, "p:machias")).toBe(0); // only weekly covered it
    expect(graph.stats.stories).toBe(2);
  });

  it("counts places from the links the minimum keeps", () => {
    const graph = buildGraph(
      syndicated,
      controls((c) => (c.links.minStories = 2)),
    );
    expect(graph.links.map((l) => `${l.source}>${l.target}`)).toEqual(["o:bdn>p:bangor"]);
    expect(valueOf(graph, "p:bangor")).toBe(2);
    expect(valueOf(graph, "o:weekly")).toBe(0);
    expect(graph.stats.stories).toBe(2);
  });

  it("adds mentions and other scopes only when they are switched on", () => {
    const mentions = buildGraph(
      syndicated,
      controls((c) => (c.links.mentions = true)),
    );
    expect(valueOf(mentions, "p:machias")).toBe(2);
    expect(valueOf(mentions, "o:bdn")).toBe(3);
    const national = buildGraph(
      syndicated,
      controls((c) => (c.links.scopes.national = true)),
    );
    expect(valueOf(national, "p:bangor")).toBe(3);
  });

  it("splits a node's count by topic so the parts add up to it", () => {
    const graph = buildGraph(syndicated, DEFAULT_CONTROLS);
    for (const node of graph.nodes) {
      const parts = topicCounts(graph, node.id).reduce((sum, [, n]) => sum + n, 0);
      expect(parts).toBe(node.value);
    }
    expect(topicCounts(graph, "p:bangor")).toEqual([
      ["government", 1],
      ["sports", 1],
    ]);
  });
});

describe("filter counts", () => {
  it("give each topic its count under the other filters, hidden or not", () => {
    const facets = facetCounts(
      syndicated,
      controls((c) => (c.hiddenTopics = ["sports"])),
    );
    expect(facets.topics.get("sports")).toBe(1);
    expect(facets.topics.get("government")).toBe(2); // s0 and s2
    expect(facets.topics.get("health")).toBeUndefined(); // national is off
  });

  it("give each outlet its count, shown or not, under the place filters", () => {
    const facets = facetCounts(
      syndicated,
      controls((c) => {
        c.outlets.hidden = ["weekly"];
        c.counties = ["23029"];
      }),
    );
    expect(facets.outlets.get("o:weekly")).toBe(1); // s2, about Machias
    expect(facets.outlets.get("o:bdn")).toBe(0);
  });

  it("match the graph once the choice is on", () => {
    const shown = controls(() => undefined);
    const facets = facetCounts(syndicated, shown);
    const graph = buildGraph(syndicated, shown);
    for (const outlet of syndicated.outlets) {
      expect(facets.outlets.get(outlet.id)).toBe(valueOf(graph, outlet.id));
    }
  });
});

describe("topics", () => {
  it("counts each outlet's stories in view by main topic", () => {
    const matrix = buildTopicMatrix(syndicated, DEFAULT_CONTROLS);
    expect(matrix.columns.map((c) => c.id)).toEqual(["government", "sports", "health"]);
    // Distinct stories across outlets: s0 and s2 are government, s1 sports.
    expect(matrix.columns.map((c) => c.inScope)).toEqual([2, 1, 0]);
    const bdn = matrix.rows.find((r) => r.outlet.id === "o:bdn")!;
    expect(bdn.total).toBe(2);
    expect(bdn.cells.map((c) => c.count)).toEqual([1, 1, 0]);
    expect(bdn.cells[0].share).toBeCloseTo(0.5);
  });

  it("adds up each row to the outlet's count in the graph", () => {
    const graph = buildGraph(syndicated, DEFAULT_CONTROLS);
    const matrix = buildTopicMatrix(syndicated, DEFAULT_CONTROLS, graph);
    for (const row of matrix.rows) expect(row.total).toBe(valueOf(graph, row.outlet.id));
  });

  it("drops hidden topics from the columns and from each row's share", () => {
    const matrix = buildTopicMatrix(
      syndicated,
      controls((c) => (c.hiddenTopics = ["government"])),
    );
    expect(matrix.columns.map((c) => c.id)).toEqual(["sports", "health"]);
    const bdn = matrix.rows.find((r) => r.outlet.id === "o:bdn")!;
    expect(bdn.total).toBe(1);
    expect(bdn.cells[0].share).toBe(1);
    expect(matrix.rows.some((r) => r.outlet.id === "o:weekly")).toBe(false);
  });

  it("follows the county filter, like every other view", () => {
    const matrix = buildTopicMatrix(
      syndicated,
      controls((c) => (c.counties = ["23029"])),
    );
    expect(matrix.rows.map((r) => [r.outlet.id, r.total])).toEqual([["o:weekly", 1]]);
  });
});
