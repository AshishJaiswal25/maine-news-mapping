/**
 * The days the News map counts stories from, read from two typed dates.
 *
 * Kept apart from the date boxes so the rules are testable in Node: a bound
 * left empty is open, both bounds are inclusive, and a date outside the
 * window, or a range that runs backwards, gives no period at all rather than
 * a guess at what was meant.
 */

import type { NewsPeriod, NewsWindow } from "../api/types";

/** Every day in the window. */
export const ALL_DAYS: NewsPeriod = { start: null, end: null };

export function hasPeriod(period: NewsPeriod): boolean {
  return period.start !== null || period.end !== null;
}

export function formatDay(day: string): string {
  const date = new Date(`${day}T12:00:00`);
  return Number.isNaN(date.getTime())
    ? day
    : date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** The days a period covers, its open bounds closed by the window. */
export function periodLabel(period: NewsPeriod, bounds: Pick<NewsWindow, "start" | "end">): string {
  const start = period.start ?? bounds.start;
  const end = period.end ?? bounds.end;
  return start === end ? formatDay(start) : `${formatDay(start)} – ${formatDay(end)}`;
}

export type PeriodReading = { period: NewsPeriod; error: null } | { period: null; error: string };

/** What two date boxes say, as YYYY-MM-DD or empty: a period, or why there is none. */
export function readPeriod(
  start: string,
  end: string,
  bounds: Pick<NewsWindow, "start" | "end">,
): PeriodReading {
  const outside = (day: string) => day !== "" && (day < bounds.start || day > bounds.end);
  if (outside(start) || outside(end)) {
    return {
      period: null,
      error: `Stories run from ${formatDay(bounds.start)} to ${formatDay(bounds.end)}.`,
    };
  }
  if (start !== "" && end !== "" && start > end) {
    return { period: null, error: "The first day is after the last." };
  }
  return { period: { start: start || null, end: end || null }, error: null };
}
