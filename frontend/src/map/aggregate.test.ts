/**
 * Rolling town values up to counties.
 *
 * The risk is overstatement. A county view that sums whatever it has and
 * renders it like a complete result would claim more than the town view
 * supports - and counties are the unit external benchmarks publish at, so it
 * is the view most likely to be compared against someone else's numbers.
 */

import { describe, expect, it } from "vitest";

import { countyGeoidOf, rollUpToCounties } from "./aggregate";
import { countyRendererFor } from "./applySpec";
import { COLOURS } from "./stateColouring";
import type { MapSpec, Municipality, SurveyNote } from "../api/types";

const note = (completeness: SurveyNote["completeness"]): SurveyNote => ({
  completeness,
  scopes_surveyed: [],
  last_surveyed_at: null,
  outlets_in_registry: 0,
  pending_review: 0,
  caveat: "test",
});

/** Washington County is 029, Hancock is 009. */
const muni = (county: string, seq: string): Municipality => ({
  geoid: `23${county}${seq}`,
  name: `Town ${seq}`,
  full_name: `Town ${seq} town`,
  muni_type: "town",
  county_fips: county,
  land_area_m2: 1,
  water_area_m2: 0,
  latitude: 44,
  longitude: -68,
});

const spec = (values: Record<string, number>, breaks: number[] = []): MapSpec => ({
  status: "ready",
  kind: "choropleth",
  reason: null,
  title: "",
  basemap: "gray-vector",
  extent: "maine",
  layer: {
    mode: "value_join",
    feature_service_url: null,
    definition_expression: null,
    join_key: "geoid",
    values,
    geojson: null,
  },
  renderer: breaks.length
    ? { type: "class_breaks", field: "value", breaks, ramp: "sequential" }
    : null,
  legend: { title: "", show: true },
  popup: { title_field: null, fields: [] },
  label_field: null,
  value_field: null,
  caption: null,
});

describe("countyGeoidOf", () => {
  it("is the first five digits of the subdivision id", () => {
    // This is why Census identifiers are the join key: the rollup is a string
    // slice, not a spatial operation.
    expect(countyGeoidOf("2302900380")).toBe("23029");
  });
});

describe("rollUpToCounties", () => {
  const towns = [muni("029", "00001"), muni("029", "00002"), muni("009", "00003")];

  it("sums town values into their county", () => {
    const rollup = rollUpToCounties(
      { "2302900001": 2, "2302900002": 3 },
      towns,
      note("partial"),
    );
    expect(rollup.values["23029"]).toBe(5);
  });

  it("flags a county where only some towns have data", () => {
    // Washington has two towns here and only one was surveyed.
    const rollup = rollUpToCounties({ "2302900001": 2 }, towns, note("partial"));
    expect(rollup.partial.has("23029")).toBe(true);
    expect(rollup.contributing["23029"]).toBe(1);
    expect(rollup.total["23029"]).toBe(2);
  });

  it("does not flag a fully surveyed county", () => {
    const rollup = rollUpToCounties(
      { "2302900001": 2, "2302900002": 0 },
      towns,
      note("partial"),
    );
    expect(rollup.partial.has("23029")).toBe(false);
  });

  it("omits counties with no surveyed town entirely", () => {
    // Absent from values means the renderer falls through to "not surveyed",
    // the same rule the town view uses, one level up.
    const rollup = rollUpToCounties({ "2302900001": 2 }, towns, note("partial"));
    expect(rollup.values["23009"]).toBeUndefined();
  });

  it("claims nothing when nothing has been surveyed", () => {
    const rollup = rollUpToCounties({ "2302900001": 9 }, towns, note("none"));
    expect(rollup.values).toEqual({});
  });
});

describe("countyRendererFor", () => {
  const towns = [muni("029", "00001"), muni("029", "00002")];

  it("defaults unsurveyed counties to the hatch", () => {
    const renderer = countyRendererFor(spec({}), towns, note("partial"));
    expect(renderer.defaultSymbol.style).toBe("forward-diagonal");
    expect(renderer.uniqueValueInfos).toHaveLength(0);
  });

  it("marks a partially surveyed county with the amber outline", () => {
    const renderer = countyRendererFor(spec({ "2302900001": 2 }), towns, note("partial"));
    expect(renderer.uniqueValueInfos[0].symbol.outline.color).toBe(COLOURS.partialOutline);
  });

  it("leaves a fully surveyed county with an ordinary outline", () => {
    const renderer = countyRendererFor(
      spec({ "2302900001": 2, "2302900002": 1 }),
      towns,
      note("partial"),
    );
    expect(renderer.uniqueValueInfos[0].symbol.outline.color).toBe(COLOURS.outline);
  });

  it("draws a county summing to zero as a confirmed absence, not as unknown", () => {
    const renderer = countyRendererFor(
      spec({ "2302900001": 0, "2302900002": 0 }),
      towns,
      note("partial"),
    );
    expect(renderer.uniqueValueInfos[0].symbol.color).toBe(COLOURS.noneFound);
  });

  it("keys on geoid so the county layer is never rebuilt either", () => {
    const renderer = countyRendererFor(spec({ "2302900001": 1 }), towns, note("partial"));
    expect(renderer.field).toBe("geoid");
    expect(renderer.uniqueValueInfos[0].value).toBe("23029");
  });
});
