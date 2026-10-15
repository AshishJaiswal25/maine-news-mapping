/**
 * The desert map: each place draws its own category, counties draw the share
 * of residents in deserts, and a county the index cannot see stays hatched.
 */

import { describe, expect, it } from "vitest";

import type { NewsDeserts, SurveyNote } from "../api/types";
import { countyRendererFor, rendererFor } from "./applySpec";
import { DESERT_COLOURS, DESERT_RAMP, desertRampColourFor, desertSpec } from "./deserts";
import { COLOURS, legendFor } from "./stateColouring";

const note: SurveyNote = {
  completeness: "scoped",
  scopes_surveyed: [],
  last_surveyed_at: null,
  outlets_in_registry: 0,
  pending_review: 0,
  caveat: "",
};

const deserts: NewsDeserts = {
  window: { start: "2026-09-30", end: "2026-10-14", days: 15 },
  days: 15,
  provisional: true,
  full_window_days: 90,
  rule: { civic_topics: ["government", "education"], covered_minimum: 1, civic_per_30_days: 1 },
  categories: [
    { id: "covered", label: "Covered", description: "", on_scale: true, places: 1, population: 32000 },
    { id: "thin", label: "Thin", description: "", on_scale: true, places: 0, population: 0 },
    { id: "news_desert", label: "News desert", description: "", on_scale: true, places: 1, population: 9600 },
    { id: "cant_tell", label: "Can't tell", description: "", on_scale: true, places: 1, population: 5000 },
  ],
  places: {
    "2301904000": { category: "covered", blind: null, stories: 9, civic: 3, population: 32000 },
    "2301906000": { category: "news_desert", blind: null, stories: 0, civic: 0, population: 9600 },
    "2300560545": { category: "cant_tell", blind: "county", stories: 0, civic: 0, population: 5000 },
  },
  county_values: { "23019": 23.1 },
  county_breaks: [10, 25, 50, 75, 100],
  blind_counties: ["23005"],
  headline: { desert_population: 9600, organized_population: 46600, share: 20.6 },
  population_source: "test",
  caveat: "caveat",
};

describe("desert map", () => {
  it("draws each town in its own category", () => {
    const renderer = rendererFor(desertSpec(deserts), [], note);
    const colourOf = (geoid: string) =>
      renderer.uniqueValueInfos.find((info) => info.value === geoid)?.symbol.color;
    expect(colourOf("2301904000")).toBe(DESERT_COLOURS.covered);
    expect(colourOf("2301906000")).toBe(DESERT_COLOURS.news_desert);
    const cantTell = renderer.uniqueValueInfos.find((info) => info.value === "2300560545");
    expect(cantTell?.symbol.style).toBe("forward-diagonal");
  });

  it("shades counties by the share of residents in deserts, hatching blind ones", () => {
    const renderer = countyRendererFor(desertSpec(deserts), [], note);
    expect(renderer.uniqueValueInfos).toEqual([
      { value: "23019", symbol: expect.objectContaining({ color: DESERT_RAMP[1] }) },
    ]);
    // Cumberland is absent, so it falls through to the "not surveyed" hatch.
    expect(renderer.defaultSymbol.style).toBe("forward-diagonal");
    expect(renderer.defaultSymbol.color).toBe(COLOURS.notSurveyed);
  });

  it("puts a share in the class whose upper bound covers it", () => {
    expect(desertRampColourFor(0, deserts.county_breaks)).toBe(DESERT_RAMP[0]);
    expect(desertRampColourFor(10, deserts.county_breaks)).toBe(DESERT_RAMP[0]);
    expect(desertRampColourFor(10.1, deserts.county_breaks)).toBe(DESERT_RAMP[1]);
    expect(desertRampColourFor(100, deserts.county_breaks)).toBe(DESERT_RAMP[4]);
  });

  it("lists only the categories that occur, and the blind counties at county level", () => {
    const spec = desertSpec(deserts);
    expect(legendFor(spec, "town").map((entry) => entry.label)).toEqual([
      "Covered",
      "News desert",
      "Can't tell",
    ]);
    const county = legendFor(spec, "county");
    expect(county[0].label).toBe("up to 10% of residents in deserts");
    expect(county.at(-1)?.hatched).toBe(true);
  });
});
