import { describe, expect, it } from "vitest";

import { ALL_DAYS, hasPeriod, periodLabel, readPeriod } from "./period";

const WINDOW = { start: "2026-09-30", end: "2026-11-03" };

describe("reading a date range", () => {
  it("keeps both bounds, inclusive, and leaves an empty one open", () => {
    expect(readPeriod("2026-10-05", "2026-10-12", WINDOW)).toEqual({
      period: { start: "2026-10-05", end: "2026-10-12" },
      error: null,
    });
    expect(readPeriod("2026-10-05", "", WINDOW).period).toEqual({ start: "2026-10-05", end: null });
    expect(readPeriod("", "", WINDOW).period).toEqual(ALL_DAYS);
    // One day is a range too.
    expect(readPeriod("2026-10-05", "2026-10-05", WINDOW).period).not.toBeNull();
  });

  it("gives no period for a range that runs backwards", () => {
    const reading = readPeriod("2026-10-12", "2026-10-05", WINDOW);
    expect(reading.period).toBeNull();
    expect(reading.error).toContain("after the last");
  });

  it("gives no period for a day outside the window, and says what the window is", () => {
    for (const [start, end] of [
      ["2026-09-29", ""],
      ["", "2026-11-04"],
      // A year half typed into the box.
      ["0202-10-05", ""],
    ]) {
      const reading = readPeriod(start, end, WINDOW);
      expect(reading.period).toBeNull();
      expect(reading.error).toMatch(/^Stories run from /);
    }
  });

  it("names the days a period covers, open bounds closed by the window", () => {
    expect(hasPeriod(ALL_DAYS)).toBe(false);
    expect(hasPeriod({ start: null, end: "2026-10-12" })).toBe(true);
    const label = periodLabel({ start: "2026-10-05", end: null }, WINDOW);
    expect(label).toMatch(/Oct 5 – Nov 3/);
    expect(periodLabel({ start: "2026-10-05", end: "2026-10-05" }, WINDOW)).toMatch(/^Oct 5$/);
  });
});
