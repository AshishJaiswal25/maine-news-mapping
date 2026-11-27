/**
 * Comparison maps: each region in its own colour at every unit, the colour
 * fixed by the region's key, and the places around them quiet, not hatched.
 */

import { describe, expect, it } from "vitest";

import type { District, MapSpec, Municipality, SurveyNote } from "../api/types";
import { countyRendererFor, districtRendererFor, hasMapContent, rendererFor } from "./applySpec";
import {
  BASELINE_COLOUR,
  REGION_COLOURS,
  otherPlaceSymbol,
  regionColour,
  regionLegend,
} from "./regions";
import { COLOURS } from "./stateColouring";

const note: SurveyNote = {
  completeness: "partial",
  scopes_surveyed: [],
  last_surveyed_at: null,
  outlets_in_registry: 0,
  pending_review: 0,
  caveat: "",
};

const town = (geoid: string): Municipality => ({
  geoid,
  name: geoid,
  full_name: geoid,
  muni_type: "city",
  county_fips: geoid.slice(2, 5),
  land_area_m2: 1,
  water_area_m2: 0,
  latitude: 0,
  longitude: 0,
});

function spec(layer: Partial<NonNullable<MapSpec["layer"]>>): MapSpec {
  return {
    status: "ready",
    kind: "choropleth",
    reason: null,
    title: "Bangor and Downeast",
    basemap: "gray-vector",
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
    renderer: { type: "regions", field: null, breaks: [], ramp: "sequential" },
    legend: { title: "", show: true, complete: true },
    popup: { title_field: null, fields: [] },
    regions: [
      { key: "r1", name: "Bangor" },
      { key: "r2", name: "Downeast" },
    ],
    level: "town",
    label_field: null,
    value_field: null,
    caption: null,
  };
}

const comparison = spec({
  categories: { "2301904000": "r1", "2302945000": "r2", "2300960000": "r2" },
  county_categories: { "23029": "r2", "23009": "r2" },
  district_categories: { house: { H024: "r1" } },
});

describe("region colours", () => {
  it("follow the key, not a position in a list", () => {
    expect(regionColour("r1")).toBe(REGION_COLOURS[0]);
    expect(regionColour("r4")).toBe(REGION_COLOURS[3]);
    expect(regionColour("maine")).toBe(BASELINE_COLOUR);
    // Four distinct colours, none of them the baseline grey.
    expect(new Set([...REGION_COLOURS, BASELINE_COLOUR]).size).toBe(5);
  });
});

describe("a comparison map", () => {
  it("colours each region's units at every level and leaves the rest quiet", () => {
    const towns = rendererFor(comparison, [town("2301904000"), town("2302945000")], note);
    expect(towns.defaultSymbol).toEqual(otherPlaceSymbol());
    expect(towns.defaultSymbol.style).toBeUndefined(); // not the "not surveyed" hatch
    expect(Object.fromEntries(towns.uniqueValueInfos.map((i) => [i.value, i.symbol.color]))).toEqual(
      { "2301904000": REGION_COLOURS[0], "2302945000": REGION_COLOURS[1], "2300960000": REGION_COLOURS[1] },
    );

    const counties = countyRendererFor(comparison, [], note);
    expect(counties.uniqueValueInfos.map((i) => i.value).sort()).toEqual(["23009", "23029"]);

    const house = districtRendererFor(comparison, "house", [] as District[], note);
    expect(house.uniqueValueInfos).toEqual([
      { value: "H024", symbol: expect.objectContaining({ color: REGION_COLOURS[0] }) },
    ]);
    const senate = districtRendererFor(comparison, "senate", [] as District[], note);
    expect(senate.uniqueValueInfos).toEqual([]);
  });

  it("names each region in the legend, and says where one is not drawn", () => {
    expect(regionLegend(comparison, "town").map((e) => [e.label, e.swatch])).toEqual([
      ["Bangor", REGION_COLOURS[0]],
      ["Downeast", REGION_COLOURS[1]],
      ["other places", COLOURS.quietZero],
    ]);
    expect(regionLegend(comparison, "county")[0].label).toBe("Bangor (on the town map)");
    expect(regionLegend(comparison, "senate").slice(0, 2).map((e) => e.label)).toEqual([
      "Bangor (on the town map)",
      "Downeast (on the town map)",
    ]);
  });

  it("counts as something to draw even with no values", () => {
    expect(hasMapContent(comparison)).toBe(true);
    expect(hasMapContent(spec({ categories: {} }))).toBe(false);
    expect(hasMapContent(spec({ county_categories: { "23019": "r1" } }))).toBe(true);
  });
});
