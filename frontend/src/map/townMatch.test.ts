import { describe, expect, it } from "vitest";

import type { Municipality } from "../api/types";
import { fold, matchTowns, townOptions } from "./townMatch";

const muni = (geoid: string, name: string, full_name: string): Municipality => ({
  geoid,
  name,
  full_name,
  muni_type: "town",
  county_fips: geoid.slice(2, 5),
  land_area_m2: 0,
  water_area_m2: 0,
  latitude: 44,
  longitude: -69,
});

const options = townOptions(
  [
    muni("2300560545", "Portland", "Portland city"),
    muni("2300510180", "Cape Elizabeth", "Cape Elizabeth town"),
    muni("2300560825", "South Portland", "South Portland city"),
    muni("2301939475", "Lincoln", "Lincoln town"),
    muni("2301739422", "Lincoln", "Lincoln plantation"),
    muni("2301334795", "Isle au Haut", "Isle au Haut town"),
  ],
  { "23005": "Cumberland", "23019": "Penobscot", "23017": "Oxford" },
);

const names = (query: string) => matchTowns(options, query).map((o) => o.name);

describe("townOptions", () => {
  it("uses the map's names and attaches each town's county", () => {
    const portland = options.find((o) => o.geoid === "2300560545");
    expect(portland).toEqual({ geoid: "2300560545", name: "Portland", county: "Cumberland" });
    expect(options.map((o) => o.name)).toContain("Lincoln plantation");
  });
});

describe("matchTowns", () => {
  it("puts names that start with the query first", () => {
    expect(names("port")).toEqual(["Portland", "South Portland"]);
  });

  it("finds a town by a later word in its name", () => {
    expect(names("eliz")).toEqual(["Cape Elizabeth"]);
  });

  it("ignores case, spacing and punctuation", () => {
    expect(names("ISLE-AU")).toEqual(["Isle au Haut"]);
    expect(fold("  Isle  au Haut ")).toBe("isle au haut");
  });

  it("lists both places that share a name", () => {
    expect(names("lincoln")).toEqual(["Lincoln plantation", "Lincoln town"]);
  });

  it("returns nothing for an empty or unmatched query", () => {
    expect(names("  ")).toEqual([]);
    expect(names("zzz")).toEqual([]);
  });
});
