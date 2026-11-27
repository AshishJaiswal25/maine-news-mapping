/**
 * The arithmetic and wording behind the stories-a-week chart, kept apart from
 * the drawing so it is testable in Node.
 *
 * The chart's x axis is time: each week is one slot, Monday to Sunday, so a
 * day sits a seventh of a slot further on than the day before, and a date
 * range is shaded from its first day to the end of its last.
 */

import type { NewsPeriod, NewsWindow, TrendChange, TrendWeek } from "../api/types";
import { formatDay } from "./period";

const noon = (day: string) => new Date(`${day}T12:00:00`);

/** "Nov 9 – 15", "Oct 26 – Nov 1", or one day alone: "Nov 23". */
export function weekLabel(week: Pick<TrendWeek, "start" | "end">): string {
  if (week.start === week.end) return formatDay(week.start);
  const format = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
  try {
    return format.formatRange(noon(week.start), noon(week.end));
  } catch {
    return `${formatDay(week.start)} – ${formatDay(week.end)}`;
  }
}

/**
 * What a cut week is missing, for its tooltip: the newest is still filling,
 * the oldest began before the window did.
 */
export function partialNote(week: TrendWeek, isLast: boolean): string | null {
  if (!week.partial) return null;
  const days = `${week.days} ${week.days === 1 ? "day" : "days"}`;
  return isLast ? `so far: ${days} of 7` : `${days} of 7 in the window`;
}

const stories = (n: number) => `${n.toLocaleString()} ${n === 1 ? "story" : "stories"}`;

/** The change line under the chart's heading. */
export function changeSentence(change: TrendChange): string {
  if (change.status === "too_short") return "Not enough full weeks yet to compare.";
  if (change.status === "too_few" || change.recent === null || change.before === null) {
    return "Too few stories here to call a trend.";
  }
  const { weeks, recent, before, percent, steady } = change;
  const lead = `Last ${weeks} full weeks: ${stories(recent)},`;
  const earlier = `the ${weeks} weeks before`;
  if (percent === null) return `${lead} up from none in ${earlier}.`;
  if (steady) return `${lead} about the same as ${earlier} (${before.toLocaleString()}).`;
  const direction = percent > 0 ? "more" : "fewer";
  return `${lead} ${Math.abs(percent)}% ${direction} than ${earlier} (${before.toLocaleString()}).`;
}

/**
 * Round ticks from zero to just above the tallest week: steps of 1, 2 or 5
 * times a power of ten, never more than three of them.
 */
export function axisTicks(max: number): number[] {
  const top = Math.max(1, max);
  const step = tickStep(top);
  const last = Math.ceil(top / step) * step;
  return Array.from({ length: last / step + 1 }, (_, index) => index * step);
}

function tickStep(top: number): number {
  for (let power = 1; ; power *= 10) {
    const step = [1, 2, 5].map((m) => m * power).find((s) => s * 3 >= top);
    if (step !== undefined) return step;
  }
}

/** A column with a 4px rounded top and a square foot on the baseline. */
export function columnPath(x: number, y: number, width: number, height: number, radius = 4): string {
  if (height <= 0 || width <= 0) return "";
  const r = Math.min(radius, width / 2, height);
  const right = x + width;
  const foot = y + height;
  return (
    `M${x},${foot}V${y + r}Q${x},${y} ${x + r},${y}` +
    `H${right - r}Q${right},${y} ${right},${y + r}V${foot}Z`
  );
}

/** Monday 0 to Sunday 6. */
const weekday = (day: string) => (noon(day).getDay() + 6) % 7;

/** Where a day falls, in slots from the chart's first Monday. */
export function daySlot(weeks: Pick<TrendWeek, "start" | "end">[], day: string): number | null {
  const index = weeks.findIndex((week) => week.start <= day && day <= week.end);
  return index === -1 ? null : index + weekday(day) / 7;
}

/**
 * The stretch of the chart a date range covers, in slots, its open ends closed
 * by the window; null when the range is the whole window or falls outside it.
 */
export function periodSlots(
  weeks: Pick<TrendWeek, "start" | "end">[],
  period: NewsPeriod,
  bounds: Pick<NewsWindow, "start" | "end">,
): { from: number; to: number } | null {
  if (period.start === null && period.end === null) return null;
  const from = daySlot(weeks, period.start ?? bounds.start);
  const last = daySlot(weeks, period.end ?? bounds.end);
  if (from === null || last === null) return null;
  return { from, to: last + 1 / 7 };
}

/**
 * Which weeks get a date under them: every few, counted back from the newest
 * so the latest week is always labelled, as many as fit without touching.
 */
export function labelledWeeks(count: number, slotWidth: number, labelWidth = 40): Set<number> {
  const every = Math.max(1, Math.ceil(labelWidth / Math.max(slotWidth, 1)));
  const shown = new Set<number>();
  for (let index = count - 1; index >= 0; index -= every) shown.add(index);
  return shown;
}
