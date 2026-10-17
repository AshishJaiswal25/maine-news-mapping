import { describe, expect, it } from "vitest";

import { MAX_ZOOM, focusView } from "./mapFocus";

const square = (geoid: string, x: number, y: number, size: number) => ({
  type: "Feature",
  properties: { geoid },
  geometry: {
    type: "Polygon",
    coordinates: [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]],
  },
});

// A 10 by 10 degree "state" with a 1-degree town in one corner and a speck.
const state = {
  type: "FeatureCollection",
  features: [square("big", 0, 0, 10), square("town", 8, 8, 1), square("speck", 2, 2, 0.0001)],
};

describe("focusView", () => {
  it("centres on the town and zooms until it fills about a third of the view", () => {
    const view = focusView(state, "town");
    expect(view?.center).toEqual([8.5, 8.5]);
    expect(view?.zoom).toBeCloseTo(10 / 3);
  });

  it("never zooms out past the whole state or in past the map's limit", () => {
    expect(focusView(state, "big")?.zoom).toBe(1);
    expect(focusView(state, "speck")?.zoom).toBe(MAX_ZOOM);
  });

  it("finds nothing for a GEOID the boundaries do not have", () => {
    expect(focusView(state, "nowhere")).toBeNull();
    expect(focusView(null, "town")).toBeNull();
  });
});
