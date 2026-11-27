import { describe, expect, it } from "vitest";

import type { TrendChange, TrendWeek } from "../api/types";
import { formatDay } from "./period";
import {
  axisTicks,
  changeSentence,
  columnPath,
  daySlot,
  labelledWeeks,
  partialNote,
  periodSlots,
  weekLabel,
} from "./trend";

// The window as it stood on Nov 24: Wed Sep 30 to Mon Nov 23.
const WEEKS: TrendWeek[] = [
  { start: "2026-09-30", end: "2026-10-04", days: 5, partial: true, stories: 65 },
  { start: "2026-10-05", end: "2026-10-11", days: 7, partial: false, stories: 73 },
  { start: "2026-10-12", end: "2026-10-18", days: 7, partial: false, stories: 87 },
  { start: "2026-11-23", end: "2026-11-23", days: 1, partial: true, stories: 10 },
];
const BOUNDS = { start: "2026-09-30", end: "2026-11-23" };

const change = (over: Partial<TrendChange>): TrendChange => ({
  status: "ok",
  weeks: 3,
  recent: 217,
  before: 224,
  percent: -3,
  steady: true,
  ...over,
});

describe("trend wording", () => {
  it("labels a week by its days, and a one-day week by its day", () => {
    expect(weekLabel(WEEKS[3])).toBe(formatDay("2026-11-23"));
    const label = weekLabel(WEEKS[1]);
    expect(label).toContain("5");
    expect(label).toContain("11");
  });

  it("says what a cut week is missing", () => {
    expect(partialNote(WEEKS[3], true)).toBe("so far: 1 day of 7");
    expect(partialNote(WEEKS[0], false)).toBe("5 days of 7 in the window");
    expect(partialNote(WEEKS[1], false)).toBeNull();
  });

  it("calls a gap within chance about the same, and gives a percent otherwise", () => {
    expect(changeSentence(change({}))).toBe(
      "Last 3 full weeks: 217 stories, about the same as the 3 weeks before (224).",
    );
    expect(
      changeSentence(change({ recent: 2146, before: 2359, percent: -9, steady: false })),
    ).toBe("Last 3 full weeks: 2,146 stories, 9% fewer than the 3 weeks before (2,359).");
    expect(changeSentence(change({ recent: 30, before: 10, percent: 200, steady: false }))).toBe(
      "Last 3 full weeks: 30 stories, 200% more than the 3 weeks before (10).",
    );
    expect(changeSentence(change({ recent: 22, before: 0, percent: null }))).toBe(
      "Last 3 full weeks: 22 stories, up from none in the 3 weeks before.",
    );
  });

  it("holds back when there is too little to compare", () => {
    expect(changeSentence(change({ status: "too_few", percent: null, steady: null }))).toBe(
      "Too few stories here to call a trend.",
    );
    expect(changeSentence(change({ status: "too_short", recent: null, before: null }))).toBe(
      "Not enough full weeks yet to compare.",
    );
  });
});

describe("trend geometry", () => {
  it("ticks from zero to just above the tallest week in round steps", () => {
    expect(axisTicks(94)).toEqual([0, 50, 100]);
    expect(axisTicks(874)).toEqual([0, 500, 1000]);
    expect(axisTicks(21)).toEqual([0, 10, 20, 30]);
    expect(axisTicks(3)).toEqual([0, 1, 2, 3]);
    expect(axisTicks(0)).toEqual([0, 1]);
  });

  it("draws a column square at the foot and rounded at the top", () => {
    const path = columnPath(10, 20, 24, 50);
    expect(path.startsWith("M10,70V24")).toBe(true);
    expect(path.endsWith("V70Z")).toBe(true);
    expect(columnPath(10, 20, 24, 0)).toBe("");
    // A column shorter than the corner is rounded only as far as it is tall.
    expect(columnPath(0, 0, 24, 2)).toContain("V2Q0,0 2,0");
  });

  it("places each day a seventh of a week along", () => {
    expect(daySlot(WEEKS, "2026-10-05")).toBe(1); // a Monday
    expect(daySlot(WEEKS, "2026-10-11")).toBeCloseTo(1 + 6 / 7); // its Sunday
    expect(daySlot(WEEKS, "2026-09-30")).toBeCloseTo(2 / 7); // Wednesday, first day
    expect(daySlot(WEEKS, "2026-08-01")).toBeNull();
  });

  it("shades a date range from its first day to the end of its last", () => {
    expect(periodSlots(WEEKS, { start: "2026-10-05", end: "2026-10-11" }, BOUNDS)).toEqual({
      from: 1,
      to: 2,
    });
    // An open end runs to the window's edge.
    const open = periodSlots(WEEKS, { start: "2026-10-12", end: null }, BOUNDS)!;
    expect(open.from).toBe(2);
    expect(open.to).toBeCloseTo(3 + 1 / 7);
    expect(periodSlots(WEEKS, { start: null, end: null }, BOUNDS)).toBeNull();
  });

  it("labels the newest week and as many before it as fit", () => {
    expect([...labelledWeeks(9, 32)].sort((a, b) => a - b)).toEqual([0, 2, 4, 6, 8]);
    expect(labelledWeeks(13, 22).has(12)).toBe(true);
    expect(labelledWeeks(13, 22).has(11)).toBe(false);
  });
});
