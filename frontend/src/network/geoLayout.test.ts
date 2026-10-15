import { describe, expect, it } from "vitest";

import type { County, Municipality, NetworkOutlet, NetworkPlace } from "../api/types";
import { OFFSHORE, geoPositions } from "./geoLayout";
import type { BuiltGraph, GraphNode } from "./graph";

const town = (geoid: string, lon: number, lat: number): Municipality => ({
  geoid,
  name: geoid,
  full_name: geoid,
  muni_type: "town",
  county_fips: geoid.slice(2, 5),
  land_area_m2: 0,
  water_area_m2: 0,
  latitude: lat,
  longitude: lon,
});

const outletNode = (id: string, home: string | null): GraphNode => ({
  id,
  name: id,
  kind: "outlet",
  value: 1,
  colour: "#000",
  size: 10,
  county: "",
  countyGeoid: "",
  outlet: { id, domain: id, home_geoid: home, reach: "local" } as NetworkOutlet,
});

const placeNode = (geoid: string, kind: "town" | "county" = "town"): GraphNode => ({
  id: `p:${geoid}`,
  name: geoid,
  kind,
  value: 1,
  colour: "#000",
  size: 5,
  county: "",
  countyGeoid: geoid.slice(0, 5),
  place: { id: `p:${geoid}`, geoid, kind } as NetworkPlace,
});

const graph = (nodes: GraphNode[]): BuiltGraph => ({
  nodes,
  links: [],
  stats: { outlets: 0, places: 0, deserts: 0, links: 0, stories: 0 },
});

const towns = [town("2301902795", -68.78, 44.83), town("2300560545", -70.25, 43.66)];
const counties: County[] = [
  { geoid: "23019", name: "Penobscot", full_name: "Penobscot County", land_area_m2: 0, water_area_m2: 0, latitude: 45.4, longitude: -68.6 },
];

describe("map positions", () => {
  it("puts places at their interior point and counties at theirs", () => {
    const positions = geoPositions(graph([placeNode("2300560545"), placeNode("23019", "county")]), towns, counties);
    expect(positions.get("p:2300560545")).toEqual([-70.25, 43.66]);
    expect(positions.get("p:23019")).toEqual([-68.6, 45.4]);
  });

  it("puts a lone outlet on its home town and spreads shared homes on a ring", () => {
    const positions = geoPositions(
      graph([outletNode("a", "2301902795"), outletNode("b", "2301902795"), outletNode("c", "2300560545")]),
      towns,
      counties,
    );
    expect(positions.get("c")).toEqual([-70.25, 43.66]);
    const [a, b] = [positions.get("a")!, positions.get("b")!];
    expect(a).not.toEqual(b);
    // Both stay close to Bangor.
    for (const [lon, lat] of [a, b]) {
      expect(Math.abs(lon + 68.78)).toBeLessThan(0.2);
      expect(Math.abs(lat - 44.83)).toBeLessThan(0.2);
    }
  });

  it("places an outlet with no home town offshore", () => {
    const positions = geoPositions(graph([outletNode("x", null)]), towns, counties);
    expect(positions.get("x")).toEqual(OFFSHORE);
  });
});
