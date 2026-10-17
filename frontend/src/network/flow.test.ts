import { describe, expect, it } from "vitest";

import type { NetworkData } from "../api/types";
import { DEFAULT_CONTROLS, type NetworkControls, buildGraph } from "./graph";
import { FLOW_COLOURS, buildFlow } from "./flow";

const counties = { "23019": "Penobscot County", "23029": "Washington County" };
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i);

const town = (id: string, name: string, county: string) => ({
  id: `p:${id}`,
  geoid: id,
  name,
  kind: "town" as const,
  county_geoid: county,
  county: counties[county as keyof typeof counties],
  muni_type: "town" as const,
  stories: 0,
});

// bdn (statewide, Bangor) and weekly (local, Machias). Story 14 ran in both,
// weekly first, so it is weekly's in the flow and once at Machias everywhere.
const data: NetworkData = {
  window: null,
  tagged_groups: 0,
  total_groups: 0,
  caveat: "",
  topics: [],
  outlet_topics: [],
  county_links: [],
  places: [
    town("2301904000", "Bangor", "23019"),
    town("2302945000", "Machias", "23029"),
    town("2302940000", "Lubec", "23029"),
    {
      id: "p:23029",
      geoid: "23029",
      name: "Washington County",
      kind: "county",
      county_geoid: "23029",
      county: "Washington County",
      muni_type: "county",
      stories: 0,
    },
  ],
  outlets: [
    {
      id: "o:bdn",
      domain: "bdn",
      home_town: "Bangor",
      home_geoid: "2301904000",
      home_county: "Penobscot",
      reach: "statewide",
      verified: true,
      stories: 0,
      tagged_stories: 0,
    },
    {
      id: "o:weekly",
      domain: "weekly",
      home_town: "Machias",
      home_geoid: "2302945000",
      home_county: "Washington",
      reach: "local",
      verified: true,
      stories: 0,
      tagged_stories: 0,
    },
  ],
  story_ids: range(0, 21).map(String),
  story_outlets: range(0, 21).map((i) => (i === 14 ? [1, 0] : i === 13 || i >= 15 && i <= 16 ? [1] : [0])),
  links: [
    { source: "o:bdn", target: "p:2301904000", role: "primary", scope: "local", topic: "government", stories: 10, groups: range(0, 9) },
    { source: "o:bdn", target: "p:2302945000", role: "primary", scope: "local", topic: "government", stories: 4, groups: [10, 11, 12, 14] },
    { source: "o:weekly", target: "p:2302945000", role: "primary", scope: "local", topic: "government", stories: 2, groups: [13, 14] },
    { source: "o:weekly", target: "p:2302940000", role: "primary", scope: "local", topic: "government", stories: 2, groups: [15, 16] },
    { source: "o:bdn", target: "p:23029", role: "primary", scope: "local", topic: "government", stories: 4, groups: range(17, 20) },
    { source: "o:bdn", target: "p:2302945000", role: "mentioned", scope: "local", topic: "government", stories: 1, groups: [21] },
  ],
};

function withControls(patch: (c: NetworkControls) => void): NetworkControls {
  const copy = structuredClone(DEFAULT_CONTROLS);
  patch(copy);
  return copy;
}

describe("buildFlow", () => {
  it("counts each county's stories once, matching the other views", () => {
    const flow = buildFlow(data, DEFAULT_CONTROLS, counties);
    const wash = flow.counties.find((c) => c.geoid === "23029")!;
    // Machias 10-14, Lubec 15-16, county-wide 17-20: eleven stories, not twelve.
    expect(wash.total).toBe(11);
    expect(flow.links.filter((l) => l.target === "to:23029").reduce((s, l) => s + l.value, 0)).toBe(11);
    expect(flow.total).toBe(21);
  });

  it("credits a story many outlets ran to the one that published it first", () => {
    const flow = buildFlow(data, DEFAULT_CONTROLS, counties);
    const wash = flow.counties.find((c) => c.geoid === "23029")!;
    expect(wash).toMatchObject({ inCounty: 4, statewide: 7, otherLocal: 0 });
  });

  it("adds mentions only under the mentions toggle", () => {
    const flow = buildFlow(data, withControls((c) => (c.links.mentions = true)), counties);
    expect(flow.counties.find((c) => c.geoid === "23029")?.total).toBe(12);
  });

  it("colours in-county flows apart from imported ones", () => {
    const flow = buildFlow(data, DEFAULT_CONTROLS, counties);
    const home = flow.links.find((l) => l.source === "from:23019" && l.target === "to:23019");
    const away = flow.links.find((l) => l.source === "from:23019" && l.target === "to:23029");
    expect(home?.colour).toBe(FLOW_COLOURS.inCounty);
    expect(away?.colour).toBe(FLOW_COLOURS.statewide);
  });

  it("ranks counties by how little of their coverage is produced at home", () => {
    const flow = buildFlow(data, DEFAULT_CONTROLS, counties);
    expect(flow.counties.map((c) => c.geoid)).toEqual(["23029", "23019"]);
  });

  it("can hide in-county flows without changing the ranking or the total", () => {
    const flow = buildFlow(data, withControls((c) => (c.flow.crossCountyOnly = true)), counties);
    expect(flow.links.every((l) => !l.inCounty)).toBe(true);
    expect(flow.counties.find((c) => c.geoid === "23019")?.inCounty).toBe(10);
    expect(flow.total).toBe(21);
  });

  it("puts outlets in a middle column when asked", () => {
    const flow = buildFlow(data, withControls((c) => (c.flow.outletsColumn = true)), counties);
    expect(flow.nodes.find((n) => n.id === "o:bdn")?.depth).toBe(1);
    expect(flow.nodes.find((n) => n.id === "to:23029")?.depth).toBe(2);
    expect(flow.links.some((l) => l.source === "from:23019" && l.target === "o:bdn")).toBe(true);
  });

  it("follows the outlet filter like the graph", () => {
    const flow = buildFlow(data, withControls((c) => (c.outlets.hidden = ["weekly"])), counties);
    // Without weekly, story 14 is bdn's; 13, 15 and 16 leave the flow.
    expect(flow.counties.find((c) => c.geoid === "23029")).toMatchObject({ total: 8, statewide: 8 });
  });
});

describe("buildFlow by town", () => {
  const byTown = (patch: (c: NetworkControls) => void = () => undefined) =>
    withControls((c) => {
      c.flow.unit = "town";
      patch(c);
    });

  it("totals each town exactly as the graph counts it", () => {
    const controls = byTown();
    const graph = buildGraph(data, controls);
    const flow = buildFlow(data, controls, counties, graph);
    for (const share of flow.counties) {
      expect(share.total).toBe(graph.nodes.find((n) => n.id === `p:${share.geoid}`)?.value);
    }
  });

  it("joins the newsroom's home town to the subject town, skipping county-wide stories", () => {
    const flow = buildFlow(data, byTown(), counties);
    expect(flow.total).toBe(17);
    expect(flow.links.some((l) => l.target === "to:23029")).toBe(false);
    const home = flow.links.find((l) => l.source === "from:2301904000" && l.target === "to:2301904000");
    expect(home?.colour).toBe(FLOW_COLOURS.inCounty);
  });

  it("splits a town's coverage into home town, same county and elsewhere", () => {
    const flow = buildFlow(data, byTown(), counties);
    expect(flow.counties.find((c) => c.geoid === "2302940000")).toMatchObject({
      total: 2,
      inCounty: 0,
      otherLocal: 2,
      sameCounty: 2,
    });
    expect(flow.counties.find((c) => c.geoid === "2302945000")).toMatchObject({
      total: 5,
      inCounty: 2,
      statewide: 3,
      sameCounty: 2,
    });
  });

  it("merges towns beyond the top N without losing their stories", () => {
    const flow = buildFlow(data, byTown((c) => (c.flow.topTowns = 1)), counties);
    expect(flow.merged).toBe(2);
    expect(flow.nodes.find((n) => n.id === "to:other")?.label).toBe("Other 2 towns");
    expect(flow.links.reduce((sum, l) => sum + l.value, 0)).toBe(flow.total);
  });

  it("can hide the merged towns from the chart but not the totals", () => {
    const flow = buildFlow(
      data,
      byTown((c) => {
        c.flow.topTowns = 1;
        c.flow.showOther = false;
      }),
      counties,
    );
    expect(flow.nodes.some((n) => n.id === "to:other")).toBe(false);
    expect(flow.total).toBe(17);
  });

  it("ranks towns busiest first", () => {
    const flow = buildFlow(data, byTown(), counties);
    expect(flow.counties.map((c) => c.geoid)).toEqual(["2301904000", "2302945000", "2302940000"]);
  });
});

describe("buildFlow topics", () => {
  it("applies the topic filter to county flows", () => {
    const all = buildFlow(data, DEFAULT_CONTROLS, counties);
    const none = buildFlow(data, withControls((c) => (c.hiddenTopics = ["government"])), counties);
    expect(all.total).toBeGreaterThan(0);
    expect(none.total).toBe(0);
  });
});
