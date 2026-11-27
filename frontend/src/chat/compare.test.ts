/**
 * Laying out a comparison: the answer's charts lead, values read in their
 * units, end labels never overlap, and the rows turn on their side.
 */

import { describe, expect, it } from "vitest";

import type { CompareChart, CompareRegion, Comparison } from "../api/types";
import {
  barPath,
  chartsInOrder,
  formatValue,
  shortName,
  sideBySide,
  spreadLabels,
  unitAfter,
} from "./compare";

const chart = (id: CompareChart["id"]): CompareChart => ({
  id,
  title: id,
  form: "bars",
  unit: "stories",
  categories: [],
  category_ids: [],
  series: [],
  note: null,
});

const regions: CompareRegion[] = [
  { key: "r1", name: "Bangor", kind: "town", parts: ["Bangor"], population: 32446, stories: 614 },
  { key: "maine", name: "All of Maine", kind: "state", parts: [], population: null, stories: 6278 },
];

const comparison = (shown: CompareChart["id"][]): Comparison => ({
  title: "Bangor and All of Maine",
  window: "Sep 30 to Nov 25, 2026",
  topic: null,
  regions,
  charts: [chart("stories"), chart("per_resident"), chart("topics"), chart("outlets")],
  shown,
});

describe("chartsInOrder", () => {
  it("leads with the answer's picks in its order, the rest behind them", () => {
    const { lead, more } = chartsInOrder(comparison(["topics", "stories"]));
    expect(lead.map((c) => c.id)).toEqual(["topics", "stories"]);
    expect(more.map((c) => c.id)).toEqual(["per_resident", "outlets"]);
  });

  it("shows the first chart when nothing usable was picked", () => {
    const { lead, more } = chartsInOrder(comparison(["weekly"]));
    expect(lead.map((c) => c.id)).toEqual(["stories"]);
    expect(more).toHaveLength(3);
  });
});

describe("formatValue", () => {
  it("reads each unit the way the charts label it", () => {
    expect(formatValue(6278, "stories")).toBe((6278).toLocaleString());
    expect(formatValue(189.24, "stories per 10,000 residents")).toBe("189.2");
    expect(formatValue(4.0, "stories per 10,000 residents")).toBe("4.0");
    expect(formatValue(21.4, "% of each place's stories")).toBe("21%");
    expect(formatValue(0.3, "% of residents")).toBe("<1%");
    expect(formatValue(0, "% of residents")).toBe("0%");
    expect(formatValue(null, "stories")).toBe("—");
    expect(unitAfter(1, "stories")).toBe("story");
    expect(unitAfter(3, "% of residents")).toBe("of residents");
  });
});

describe("spreadLabels", () => {
  it("leaves labels that are already apart where they are", () => {
    expect(spreadLabels([20, 80, 50], 12, 0, 100)).toEqual([20, 80, 50]);
  });

  it("pushes close labels apart, keeping their order", () => {
    const placed = spreadLabels([50, 52, 51], 12, 0, 100);
    const sorted = [...placed].sort((a, b) => a - b);
    expect(sorted[1] - sorted[0]).toBeGreaterThanOrEqual(12);
    expect(sorted[2] - sorted[1]).toBeGreaterThanOrEqual(12);
    expect(placed[0]).toBeLessThan(placed[2]); // 50 stays above 51
    expect(placed[2]).toBeLessThan(placed[1]); // 51 stays above 52
  });

  it("settles back up from the bottom edge", () => {
    const placed = spreadLabels([98, 99, 100], 12, 0, 100);
    expect(Math.max(...placed)).toBe(100);
    expect(Math.min(...placed)).toBe(76);
  });
});

describe("drawing helpers", () => {
  it("rounds only a bar's data end", () => {
    const d = barPath(10, 0, 50, 14);
    expect(d.startsWith("M10,0 H56")).toBe(true);
    expect(d.endsWith("H10 Z")).toBe(true);
    expect(barPath(10, 0, 0, 14)).toBe("");
  });

  it("shortens names to fit, compact forms before cutting", () => {
    expect(shortName("Bangor", 10)).toBe("Bangor");
    expect(shortName("Washington County", 12)).toBe("Washington");
    expect(shortName("House District 7", 12)).toBe("HD 7");
    expect(shortName("Senate District 30", 12)).toBe("SD 30");
    expect(shortName("Washington County", 8)).toBe("Washing…");
    expect(shortName("Midcoast and Downeast", 12)).toBe("Midcoast an…");
  });
});

describe("sideBySide", () => {
  const rows = [
    { place: "Bangor", kind: "town", stories: 614, per_10k_residents: 189.2, desert_map: "Covered" },
    { place: "All of Maine", kind: "all of Maine", stories: 6278, per_10k_residents: 44.7, desert_map: null },
  ];

  it("turns one row per place into one row per measure", () => {
    expect(sideBySide(rows, regions)).toEqual([
      { measure: "Kind", values: ["town", "all of Maine"] },
      { measure: "Stories", values: [(614).toLocaleString(), (6278).toLocaleString()] },
      { measure: "Stories per 10,000 residents", values: ["189.2", "44.7"] },
      { measure: "Desert map", values: ["Covered", "—"] },
    ]);
  });

  it("gives up when the rows are not one per region", () => {
    expect(sideBySide(rows.slice(0, 1), regions)).toBeNull();
    expect(sideBySide([...rows].reverse(), regions)).toBeNull();
  });
});
