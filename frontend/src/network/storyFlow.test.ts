import { describe, expect, it } from "vitest";

import type { GraphLink } from "./graph";
import { FLOW, fadeAt, linksFor, quadAt, radiusFor } from "./storyFlow";

const link = (source: string, target: string, value: number): GraphLink => ({
  source,
  target,
  value,
  groups: new Set(),
});

describe("quadAt", () => {
  it("runs from the first point to the last through the curve", () => {
    expect(quadAt([0, 0], [5, 10], [10, 0], 0)).toEqual([0, 0]);
    expect(quadAt([0, 0], [5, 10], [10, 0], 1)).toEqual([10, 0]);
    // Halfway sits halfway to the control point, as on a drawn quadratic.
    expect(quadAt([0, 0], [5, 10], [10, 0], 0.5)).toEqual([5, 5]);
  });
});

describe("linksFor", () => {
  const links = [
    link("o:a", "p:1", 2),
    link("o:b", "p:1", 9),
    link("o:a", "p:2", 5),
    link("o:b", "p:3", 1),
  ];

  it("takes an outlet's links and a town's links, heaviest first", () => {
    expect(linksFor(links, "o:a")).toEqual([2, 0]);
    expect(linksFor(links, "p:1")).toEqual([1, 0]);
    expect(linksFor(links, "p:9")).toEqual([]);
  });

  it("keeps only the heaviest when a node has many links", () => {
    expect(linksFor(links, "o:b", 1)).toEqual([1]);
    const many = Array.from({ length: 200 }, (_, i) => link("o:x", `p:${i}`, i));
    expect(linksFor(many, "o:x")).toHaveLength(FLOW.maxLinks);
  });
});

describe("dots", () => {
  it("stay hidden inside the outlet, then fade in, and out at the town", () => {
    expect(fadeAt(0)).toBe(0);
    expect(fadeAt(0.1)).toBe(0);
    expect(fadeAt(0.18)).toBeGreaterThan(0);
    expect(fadeAt(0.5)).toBe(1);
    expect(fadeAt(1)).toBe(0);
  });

  it("grow with the link's stories, within bounds", () => {
    expect(radiusFor(9, 9)).toBe(FLOW.maxRadius);
    expect(radiusFor(1, 9)).toBeGreaterThan(FLOW.minRadius);
    expect(radiusFor(1, 9)).toBeLessThan(radiusFor(4, 9));
  });
});
