import { describe, expect, it } from "vitest";

import type { NetworkData } from "../api/types";
import {
  DEFAULT_CONTROLS,
  type NetworkControls,
  NODE_COLOURS,
  buildGraph,
  buildTopicMatrix,
  neighbours,
  quantileBreaks,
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

describe("topics", () => {
  const withTopics: NetworkData = {
    ...data,
    topics: [
      {
        id: "government",
        label: "Local government and elections",
        short: "Government",
        covers: "",
        stories: 4,
        by_scope: { local: 3, national: 1 },
      },
      {
        id: "sports",
        label: "Sports and recreation",
        short: "Sports",
        covers: "",
        stories: 1,
        by_scope: { local: 1 },
      },
      { id: "health", label: "Health", short: "Health", covers: "", stories: 0, by_scope: {} },
    ],
    outlet_topics: [
      // bdn ran three local government stories and one about sports.
      { source: "o:bdn", topic: "government", scope: "local", stories: 3 },
      { source: "o:bdn", topic: "sports", scope: "local", stories: 1 },
      { source: "o:bdn", topic: "government", scope: "national", stories: 1 },
      { source: "o:weekly", topic: "sports", scope: "local", stories: 1 },
    ],
  };

  it("hides links whose main topic is filtered out", () => {
    const graph = buildGraph(
      withTopics,
      controls((c) => (c.hiddenTopics = ["sports"])),
    );
    expect(graph.links.some((l) => l.source === "o:weekly")).toBe(false);
    expect(graph.links.find((l) => l.target === "p:bangor")?.value).toBe(2);
  });

  it("counts each outlet's stories by topic within the allowed scopes", () => {
    const matrix = buildTopicMatrix(withTopics, DEFAULT_CONTROLS);
    expect(matrix.columns.map((c) => c.id)).toEqual(["government", "sports", "health"]);
    // National is off by default: its government story is left out of both.
    expect(matrix.columns[0].inScope).toBe(3);
    const bdn = matrix.rows.find((r) => r.outlet.id === "o:bdn")!;
    expect(bdn.total).toBe(4);
    expect(bdn.cells.map((c) => c.count)).toEqual([3, 1, 0]);
    expect(bdn.cells[0].share).toBeCloseTo(0.75);
    // Busiest outlet first.
    expect(matrix.rows[0].outlet.id).toBe("o:bdn");
  });

  it("drops hidden topics from the columns and from each row's share", () => {
    const matrix = buildTopicMatrix(
      withTopics,
      controls((c) => (c.hiddenTopics = ["government"])),
    );
    expect(matrix.columns.map((c) => c.id)).toEqual(["sports", "health"]);
    const bdn = matrix.rows.find((r) => r.outlet.id === "o:bdn")!;
    expect(bdn.total).toBe(1);
    expect(bdn.cells[0].share).toBe(1);
  });

  it("leaves out outlets with nothing in view", () => {
    const matrix = buildTopicMatrix(
      withTopics,
      controls((c) => (c.hiddenTopics = ["sports", "health"])),
    );
    expect(matrix.rows.map((r) => r.outlet.id)).toEqual(["o:bdn"]);
  });
});
