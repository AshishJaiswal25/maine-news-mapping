import { describe, expect, it } from "vitest";

import type { NetworkData } from "../api/types";
import { DEFAULT_CONTROLS, type NetworkControls } from "./graph";
import { FLOW_COLOURS, buildFlow } from "./flow";

const counties = { "23019": "Penobscot County", "23029": "Washington County" };

const data: NetworkData = {
  window: null,
  tagged_groups: 0,
  total_groups: 0,
  caveat: "",
  topics: [],
  outlet_topics: [],
  places: [
    {
      id: "p:2301904000",
      geoid: "2301904000",
      name: "Bangor city",
      kind: "town",
      county_geoid: "23019",
      county: "Penobscot County",
      muni_type: "city",
      stories: 0,
    },
    {
      id: "p:2302945000",
      geoid: "2302945000",
      name: "Machias town",
      kind: "town",
      county_geoid: "23029",
      county: "Washington County",
      muni_type: "town",
      stories: 0,
    },
    {
      id: "p:2302940000",
      geoid: "2302940000",
      name: "Lubec town",
      kind: "town",
      county_geoid: "23029",
      county: "Washington County",
      muni_type: "town",
      stories: 0,
    },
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
  links: [
    {
      source: "o:bdn",
      target: "p:2301904000",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 10,
    },
    {
      source: "o:bdn",
      target: "p:2302945000",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 3,
    },
    {
      source: "o:weekly",
      target: "p:2302945000",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 1,
    },
    {
      source: "o:weekly",
      target: "p:2302940000",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 2,
    },
    {
      source: "o:bdn",
      target: "p:23029",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 4,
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
  county_links: [
    {
      source: "o:bdn",
      county_geoid: "23019",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 10,
    },
    {
      source: "o:bdn",
      county_geoid: "23029",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 3,
    },
    {
      source: "o:weekly",
      county_geoid: "23029",
      role: "primary",
      scope: "local",
      topic: "government",
      stories: 1,
    },
    {
      source: "o:bdn",
      county_geoid: "23029",
      role: "mentioned",
      scope: "local",
      topic: "government",
      stories: 5,
    },
  ],
};

function withControls(patch: (c: NetworkControls) => void): NetworkControls {
  const copy = structuredClone(DEFAULT_CONTROLS);
  patch(copy);
  return copy;
}

describe("buildFlow", () => {
  it("joins home county to subject county, mentions excluded by default", () => {
    const flow = buildFlow(data, DEFAULT_CONTROLS, counties);
    const wash = flow.links.filter((l) => l.target === "to:23029");
    expect(wash.reduce((s, l) => s + l.value, 0)).toBe(4);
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
    const wash = flow.counties[0];
    expect(wash).toMatchObject({ total: 4, inCounty: 1, statewide: 3, otherLocal: 0 });
  });

  it("can hide in-county flows without changing the ranking", () => {
    const flow = buildFlow(
      data,
      withControls((c) => (c.flow.crossCountyOnly = true)),
      counties,
    );
    expect(flow.links.every((l) => !l.inCounty)).toBe(true);
    expect(flow.counties.find((c) => c.geoid === "23019")?.inCounty).toBe(10);
  });

  it("puts outlets in a middle column when asked", () => {
    const flow = buildFlow(
      data,
      withControls((c) => (c.flow.outletsColumn = true)),
      counties,
    );
    expect(flow.nodes.find((n) => n.id === "o:bdn")?.depth).toBe(1);
    expect(flow.nodes.find((n) => n.id === "to:23029")?.depth).toBe(2);
    expect(flow.links.some((l) => l.source === "from:23019" && l.target === "o:bdn")).toBe(true);
  });
});

describe("buildFlow by town", () => {
  const town = (patch: (c: NetworkControls) => void = () => undefined) =>
    withControls((c) => {
      c.flow.unit = "town";
      patch(c);
    });

  it("joins the newsroom's home town to the subject town, skipping county-wide stories", () => {
    const flow = buildFlow(data, town(), counties);
    expect(flow.total).toBe(16);
    expect(flow.links.some((l) => l.target === "to:23029")).toBe(false);
    const home = flow.links.find(
      (l) => l.source === "from:2301904000" && l.target === "to:2301904000",
    );
    expect(home?.colour).toBe(FLOW_COLOURS.inCounty);
  });

  it("splits a town's coverage into home town, same county and elsewhere", () => {
    const flow = buildFlow(data, town(), counties);
    const lubec = flow.counties.find((c) => c.geoid === "2302940000");
    // The Machias weekly covers Lubec: not its home town, but its county.
    expect(lubec).toMatchObject({ total: 2, inCounty: 0, otherLocal: 2, sameCounty: 2 });
    const machias = flow.counties.find((c) => c.geoid === "2302945000");
    expect(machias).toMatchObject({ total: 4, inCounty: 1, statewide: 3, sameCounty: 1 });
  });

  it("merges towns beyond the top N without losing their stories", () => {
    const flow = buildFlow(
      data,
      town((c) => (c.flow.topTowns = 1)),
      counties,
    );
    expect(flow.merged).toBe(2);
    const other = flow.nodes.find((n) => n.id === "to:other");
    expect(other?.label).toBe("Other 2 towns");
    const shown = flow.links.reduce((sum, l) => sum + l.value, 0);
    expect(shown).toBe(flow.total);
  });

  it("can hide the merged towns from the chart but not the totals", () => {
    const flow = buildFlow(
      data,
      town((c) => {
        c.flow.topTowns = 1;
        c.flow.showOther = false;
      }),
      counties,
    );
    expect(flow.nodes.some((n) => n.id === "to:other")).toBe(false);
    expect(flow.total).toBe(16);
  });

  it("ranks towns busiest first", () => {
    const flow = buildFlow(data, town(), counties);
    expect(flow.counties.map((c) => c.geoid)).toEqual(["2301904000", "2302945000", "2302940000"]);
  });
});

describe("buildFlow topics", () => {
  it("applies the topic filter to county flows", () => {
    const all = buildFlow(data, DEFAULT_CONTROLS, counties);
    const none = buildFlow(
      data,
      withControls((c) => (c.hiddenTopics = ["government"])),
      counties,
    );
    expect(all.total).toBeGreaterThan(0);
    expect(none.total).toBe(0);
  });
});
