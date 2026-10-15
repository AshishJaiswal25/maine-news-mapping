import { describe, expect, it } from "vitest";

import type { Municipality } from "../api/types";
import { displayNames } from "./names";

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

describe("display names", () => {
  it("drops the form, except where two places share a name", () => {
    const names = displayNames([
      muni("2300560545", "Portland", "Portland city"),
      muni("2301939475", "Lincoln", "Lincoln town"),
      muni("2301739422", "Lincoln", "Lincoln plantation"),
    ]);
    expect(names["2300560545"]).toBe("Portland");
    expect(names["2301939475"]).toBe("Lincoln town");
    expect(names["2301739422"]).toBe("Lincoln plantation");
  });
});
