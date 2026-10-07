/**
 * The three-state rule is the one piece of interface logic worth pinning.
 *
 * Every test here corresponds to a way the map could tell a lie: showing an
 * unsurveyed town as having no news, showing a confirmed absence as unknown, or
 * putting "not surveyed" on the same visual scale as a low coverage count.
 */

import { describe, expect, it } from "vitest";

import { rendererFor } from "./applySpec";
import {
  COLOURS,
  coverageFor,
  isGoverned,
  legendFor,
  rampColourFor,
  symbolFor,
} from "./stateColouring";
import type { MapSpec, Municipality, SurveyNote } from "../api/types";

const note = (completeness: SurveyNote["completeness"]): SurveyNote => ({
  completeness,
  scopes_surveyed: completeness === "none" ? [] : ["Washington County, Maine"],
  last_surveyed_at: null,
  outlets_in_registry: completeness === "none" ? 0 : 4,
  pending_review: 0,
  caveat: "test",
});

const municipality = (
  geoid: string,
  muni_type: Municipality["muni_type"] = "town",
): Municipality => ({
  geoid,
  name: `Town ${geoid}`,
  full_name: `Town ${geoid} town`,
  muni_type,
  county_fips: "029",
  land_area_m2: 1,
  water_area_m2: 0,
  latitude: 44,
  longitude: -68,
});

const spec = (values: Record<string, number>, over: Partial<MapSpec> = {}): MapSpec => ({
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
  renderer: null,
  legend: { title: "", show: true },
  popup: { title_field: null, fields: [] },
  label_field: null,
  value_field: null,
  caption: null,
  ...over,
});

describe("coverageFor", () => {
  it("treats a positive value as covered", () => {
    expect(coverageFor("2300100000", { "2300100000": 3 }, "partial")).toBe("covered");
  });

  it("treats an explicit zero as a finding, not as unknown", () => {
    // We surveyed here and found nothing. That is a result worth drawing.
    expect(coverageFor("2300100000", { "2300100000": 0 }, "partial")).toBe("none_found");
  });

  it("treats an absent geoid as not surveyed, never as zero coverage", () => {
    // The API sends a GEOID only when it has something to say about it, so
    // missing and measured-as-zero are different inputs.
    expect(coverageFor("2300100000", {}, "partial")).toBe("not_surveyed");
  });

  it("forces not_surveyed everywhere when nothing has been surveyed", () => {
    // Guards against a stale or malformed value map implying coverage that no
    // completed run supports.
    expect(coverageFor("2300100000", { "2300100000": 5 }, "none")).toBe("not_surveyed");
  });
});

describe("symbolFor", () => {
  it("hatches not_surveyed rather than shading it", () => {
    // A pale fill on a sequential ramp reads as "almost no coverage".
    const symbol = symbolFor("not_surveyed", true);
    expect(symbol.style).toBe("forward-diagonal");
  });

  it("gives covered and none_found distinct solid fills", () => {
    expect(symbolFor("covered", true).color).toBe(COLOURS.covered);
    expect(symbolFor("none_found", true).color).toBe(COLOURS.noneFound);
    expect(symbolFor("covered", true).style).toBeUndefined();
  });

  it("marks places with no municipal government with a dashed outline", () => {
    expect(symbolFor("none_found", false).outline.style).toBe("dash");
    expect(symbolFor("none_found", true).outline.style).toBeUndefined();
  });
});

describe("isGoverned", () => {
  it("excludes unorganized territory and gores", () => {
    // These have no selectboard to cover, so they always rank as extreme
    // deserts for reasons that are structural rather than journalistic.
    expect(isGoverned("unorganized")).toBe(false);
    expect(isGoverned("gore")).toBe(false);
    expect(isGoverned("town")).toBe(true);
    expect(isGoverned("plantation")).toBe(true);
    expect(isGoverned("reservation")).toBe(true);
  });
});

describe("rampColourFor", () => {
  it("places values in ascending break order", () => {
    const breaks = [1, 3, 10];
    expect(rampColourFor(1, breaks)).not.toBe(rampColourFor(5, breaks));
    expect(rampColourFor(99, breaks)).toBe(rampColourFor(11, breaks));
  });
});

describe("rendererFor", () => {
  it("defaults unmentioned towns to not surveyed", () => {
    const renderer = rendererFor(spec({}), [municipality("2300100000")], note("partial"));
    expect(renderer.defaultSymbol.style).toBe("forward-diagonal");
  });

  it("emits no per-town entry for an ordinary unsurveyed town", () => {
    // Those fall through to the default symbol, which keeps 529 features from
    // producing 529 renderer entries on every answer.
    const renderer = rendererFor(spec({}), [municipality("2300100000")], note("partial"));
    expect(renderer.uniqueValueInfos).toHaveLength(0);
  });

  it("still emits an entry for an unsurveyed ungoverned place", () => {
    // Its dashed outline is a fact about Maine, independent of what we surveyed.
    const renderer = rendererFor(
      spec({}),
      [municipality("2300100000", "unorganized")],
      note("partial"),
    );
    expect(renderer.uniqueValueInfos).toHaveLength(1);
    expect(renderer.uniqueValueInfos[0].symbol.outline.style).toBe("dash");
  });

  it("grades covered towns when the spec carries class breaks", () => {
    const renderer = rendererFor(
      spec(
        { "2300100000": 1, "2300200000": 9 },
        {
          renderer: {
            type: "class_breaks",
            field: "value",
            breaks: [2, 5, 10],
            ramp: "sequential",
          },
        },
      ),
      [municipality("2300100000"), municipality("2300200000")],
      note("partial"),
    );
    const [low, high] = renderer.uniqueValueInfos;
    expect(low.symbol.color).not.toBe(high.symbol.color);
  });

  it("legend accounts for every colour the renderer can emit", () => {
    // The failure this pins was found by looking at a screenshot, not by a
    // test: towns measured at zero drew red while the legend showed them as the
    // pale bottom of the ramp. A legend that disagrees with the map is worse
    // than no legend, because it is believed.
    const breaks = [0, 1, 2, 3];
    const values = { a: 0, b: 1, c: 2, d: 3, e: 7 };
    const municipalities = Object.keys(values).map((geoid) => municipality(geoid));
    const withBreaks = spec(values, {
      renderer: { type: "class_breaks", field: "value", breaks, ramp: "sequential" },
    });

    const renderer = rendererFor(withBreaks, municipalities, note("partial"));
    const legendSwatches = new Set(legendFor(withBreaks).map((entry) => entry.swatch));

    for (const info of renderer.uniqueValueInfos) {
      expect(legendSwatches).toContain(info.symbol.color);
    }
    expect(legendSwatches).toContain(renderer.defaultSymbol.color);
  });

  it("keys on geoid, so the layer never has to be rebuilt", () => {
    const renderer = rendererFor(
      spec({ "2300100000": 2 }),
      [municipality("2300100000")],
      note("partial"),
    );
    expect(renderer.field).toBe("geoid");
    expect(renderer.uniqueValueInfos[0].value).toBe("2300100000");
  });
});

describe("quiet zero", () => {
  it("draws a measured zero in neutral grey, not alarm red, when the spec asks", () => {
    expect(symbolFor("none_found", true, true).color).toBe(COLOURS.quietZero);
    expect(symbolFor("none_found", true).color).toBe(COLOURS.noneFound);
  });

  it("keeps the dashed outline for places with no town government", () => {
    expect(symbolFor("none_found", false, true).outline.style).toBe("dash");
  });
});
