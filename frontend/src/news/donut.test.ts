import { describe, expect, it } from "vitest";

import { donutSlices } from "./donut";

const ring = { cx: 50, cy: 50, outer: 40, inner: 26 };

describe("donut slices", () => {
  it("gives each non-empty group a slice, with shares that add up to one", () => {
    const slices = donutSlices(
      [
        { id: "on_map", value: 2156 },
        { id: "mentioned", value: 410 },
        { id: "untagged", value: 0 },
        { id: "outside", value: 928 },
      ],
      ring,
    );
    expect(slices.map((s) => s.id)).toEqual(["on_map", "mentioned", "outside"]);
    expect(slices.reduce((sum, s) => sum + s.share, 0)).toBeCloseTo(1);
    expect(slices[0].share).toBeCloseTo(2156 / 3494);
  });

  it("starts at twelve o'clock and uses the large arc past half the ring", () => {
    const [big] = donutSlices([{ id: "a", value: 3 }, { id: "b", value: 1 }], ring);
    expect(big.path.startsWith("M 50.")).toBe(true);
    expect(big.path).toContain(" 0 1 1 ");
  });

  it("draws a single group as a whole ring and nothing for no stories", () => {
    expect(donutSlices([{ id: "a", value: 5 }], ring)[0].share).toBe(1);
    expect(donutSlices([{ id: "a", value: 0 }], ring)).toEqual([]);
  });
});
