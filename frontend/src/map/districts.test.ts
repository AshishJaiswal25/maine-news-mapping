/**
 * Legislative districts: rolling towns up, drawing each chamber, the legend,
 * and naming a district's towns.
 *
 * A district is not a set of whole towns, as a county is, so the risks differ:
 * a split town must count in each of its districts and be named as a part,
 * and the server's own counts must win over a sum that double-counts a story
 * about two towns in one district.
 */

import { describe, expect, it } from "vitest";

import type { District, MapSpec, NewsDeserts, SurveyNote } from "../api/types";
import { rollUpToDistricts } from "./aggregate";
import { districtRendererFor } from "./applySpec";
import { DESERT_RAMP, desertSpec } from "./deserts";
import { districtTowns } from "./names";
import { COLOURS, legendFor } from "./stateColouring";

const note: SurveyNote = {
  completeness: "scoped",
  scopes_surveyed: [],
  last_surveyed_at: null,
  outlets_in_registry: 0,
  pending_review: 0,
  caveat: "",
};

const BANGOR = "2301904000";
const BREWER = "2301906000";
const ORONO = "2301955225";

const district = (id: string, towns: [string, number][]): District => ({
  id,
  number: Number(id.slice(1)),
  name: `House District ${Number(id.slice(1))}`,
  population: 9000,
  towns: towns.map(([geoid, share]) => ({ geoid, population: 1000, share })),
});

// Brewer is split between H024 and H025.
const HOUSE = [
  district("H024", [
    [BANGOR, 1],
    [BREWER, 0.6],
  ]),
  district("H025", [
    [BREWER, 0.4],
    [ORONO, 1],
  ]),
];

const spec = (layer: Partial<MapSpec["layer"]>, renderer: Partial<MapSpec["renderer"]> = {}) =>
  ({
    status: "ready",
    kind: "choropleth",
    reason: null,
    title: "",
    basemap: "",
    extent: "maine",
    layer: {
      mode: "value_join",
      feature_service_url: null,
      definition_expression: null,
      join_key: "geoid",
      values: {},
      geojson: null,
      ...layer,
    },
    renderer: { type: "class_breaks", field: null, breaks: [2, 5], ramp: "sequential", ...renderer },
    legend: { title: "", show: true, complete: true },
    popup: { title_field: null, fields: [] },
    label_field: null,
    value_field: null,
    caption: null,
  }) as MapSpec;

describe("rollUpToDistricts", () => {
  it("counts a split town whole in each of its districts", () => {
    const rollup = rollUpToDistricts({ [BANGOR]: 3, [BREWER]: 2, [ORONO]: 1 }, HOUSE, note);
    expect(rollup.values).toEqual({ H024: 5, H025: 3 });
    expect(rollup.partial.size).toBe(0);
  });

  it("marks a district with some towns unmeasured as partial", () => {
    const rollup = rollUpToDistricts({ [BANGOR]: 3 }, HOUSE, note);
    expect(rollup.values).toEqual({ H024: 3 });
    expect([...rollup.partial]).toEqual(["H024"]);
  });
});

describe("districtRendererFor", () => {
  it("trusts the server's district counts over a sum of towns", () => {
    // One story about Bangor and Brewer: the towns say 2, the server says 1.
    const renderer = districtRendererFor(
      spec(
        { values: { [BANGOR]: 1, [BREWER]: 1 }, district_values: { house: { H024: 1, H025: 1 } } },
        { district_breaks: { house: [1] } },
      ),
      "house",
      HOUSE,
      note,
    );
    expect(renderer.uniqueValueInfos.map((info) => info.value)).toEqual(["H024", "H025"]);
    const h024 = renderer.uniqueValueInfos.find((info) => info.value === "H024");
    const h025 = renderer.uniqueValueInfos.find((info) => info.value === "H025");
    expect(h024?.symbol).toEqual(h025?.symbol);
  });

  it("sums towns when an answer brings town values only", () => {
    const renderer = districtRendererFor(spec({ values: { [ORONO]: 4 } }), "house", HOUSE, note);
    expect(renderer.uniqueValueInfos.map((info) => info.value)).toEqual(["H025"]);
    // H024 has no measured town, so it falls through to "not surveyed".
    expect(renderer.defaultSymbol.color).toBe(COLOURS.notSurveyed);
  });

  it("uses the chamber's own breaks in the legend when it brought its own values", () => {
    const withDistricts = spec(
      { district_values: { house: { H024: 40 } } },
      { breaks: [1, 2], district_breaks: { house: [10, 40] } },
    );
    expect(legendFor(withDistricts, "house").map((entry) => entry.label)).toContain("up to 40");
    // The Senate brought nothing of its own, so it falls back to the town breaks.
    expect(legendFor(withDistricts, "senate").map((entry) => entry.label)).toContain("up to 2");
  });
});

describe("desert districts", () => {
  const deserts = {
    window: null,
    days: 90,
    provisional: false,
    full_window_days: 90,
    rule: { civic_topics: [], covered_minimum: 3, civic_per_30_days: 1 },
    categories: [],
    places: {},
    county_values: {},
    county_breaks: [10, 25, 50, 75, 100],
    district_values: { house: { H024: 20 }, senate: {} },
    blind_counties: [],
    headline: { desert_population: null, organized_population: null, share: null },
    population_source: null,
    caveat: "",
  } as NewsDeserts;

  it("shades a district by its share and hatches one with no town to judge", () => {
    const desert = desertSpec(deserts, null, { chamber: "house", districts: HOUSE });
    const renderer = districtRendererFor(desert, "house", HOUSE, note);
    expect(renderer.uniqueValueInfos).toEqual([
      { value: "H024", symbol: expect.objectContaining({ color: DESERT_RAMP[1] }) },
    ]);
    expect(renderer.defaultSymbol.style).toBe("forward-diagonal");
    // No county is blind here, but H025 is unshaded, so its legend shows the hatch.
    expect(legendFor(desert, "house").at(-1)?.hatched).toBe(true);
    expect(legendFor(desert, "county").some((entry) => entry.hatched)).toBe(false);
  });
});

describe("districtTowns", () => {
  const names = { [BANGOR]: "Bangor", [BREWER]: "Brewer", [ORONO]: "Orono" };

  it("names a split town as a part, most residents first", () => {
    expect(districtTowns(HOUSE[0], names)).toBe("Bangor, Brewer (part)");
  });

  it("folds the rest past the limit", () => {
    expect(districtTowns(HOUSE[1], names, 1)).toBe("Brewer (part) + 1 more");
  });
});
