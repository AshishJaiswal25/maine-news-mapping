/**
 * The arithmetic and wording behind a comparison's charts, kept apart from
 * the drawing so it is testable in Node.
 *
 * Nothing here computes a number the server did not send. The charts are
 * built from counts on the server; this file only orders, formats and lays
 * them out.
 */

import type { CompareChart, CompareRegion, Comparison } from "../api/types";

/** The answer's charts first, in its order, then the rest for "More charts". */
export function chartsInOrder(comparison: Comparison): {
  lead: CompareChart[];
  more: CompareChart[];
} {
  const byId = new Map(comparison.charts.map((chart) => [chart.id, chart]));
  const lead = comparison.shown.flatMap((id) => {
    const chart = byId.get(id);
    return chart ? [chart] : [];
  });
  const picked = new Set(lead.map((chart) => chart.id));
  // An answer that picked nothing still shows something: the first chart.
  if (lead.length === 0 && comparison.charts.length > 0) {
    return { lead: [comparison.charts[0]], more: comparison.charts.slice(1) };
  }
  return { lead, more: comparison.charts.filter((chart) => !picked.has(chart.id)) };
}

/** A value in its chart's unit: "614", "189.2", "21%", "<1%". */
export function formatValue(value: number | null | undefined, unit: string): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (unit.startsWith("%")) {
    if (value > 0 && value < 0.5) return "<1%";
    return `${Math.round(value)}%`;
  }
  if (unit.includes(" per ")) {
    return value.toLocaleString(undefined, {
      minimumFractionDigits: value < 10 ? 1 : 0,
      maximumFractionDigits: 1,
    });
  }
  return Math.round(value).toLocaleString();
}

/** The unit after a value in a tooltip: "stories", or "1 story". */
export function unitAfter(value: number | null | undefined, unit: string): string {
  if (unit === "stories" && value === 1) return "story";
  if (unit === "outlets" && value === 1) return "outlet";
  return unit.startsWith("%") ? unit.replace(/^%\s*/, "") : unit;
}

/** A place's name in fewer letters: "HD 7", "SD 30", "Washington" for the county. */
export function compactName(name: string): string {
  return name
    .replace(/^House District (\d+)$/, "HD $1")
    .replace(/^Senate District (\d+)$/, "SD $1")
    .replace(/ County$/, "");
}

/**
 * A name to fit beside a chart: whole if it fits, then in its compact form,
 * then cut with an ellipsis. Districts compact before they are cut, so two of
 * them never both read "House Distri…".
 */
export function shortName(name: string, max: number): string {
  if (name.length <= max) return name;
  const compact = compactName(name);
  if (compact.length <= max) return compact;
  return `${compact.slice(0, Math.max(1, max - 1)).trimEnd()}…`;
}

/**
 * End-of-line label positions, moved apart so no two are closer than `gap`,
 * kept between `min` and `max`, and each as near its line as that allows.
 * Returned in the order given.
 */
export function spreadLabels(ys: number[], gap: number, min: number, max: number): number[] {
  const order = ys.map((y, index) => ({ y, index })).sort((a, b) => a.y - b.y);
  const placed = order.map((entry) => Math.min(max, Math.max(min, entry.y)));
  for (let i = 1; i < placed.length; i++) {
    placed[i] = Math.max(placed[i], placed[i - 1] + gap);
  }
  // Pushed off the bottom: settle back up from the last one.
  if (placed.length > 0 && placed[placed.length - 1] > max) {
    placed[placed.length - 1] = max;
    for (let i = placed.length - 2; i >= 0; i--) {
      placed[i] = Math.min(placed[i], placed[i + 1] - gap);
    }
  }
  const out = new Array<number>(ys.length);
  order.forEach((entry, rank) => {
    out[entry.index] = placed[rank];
  });
  return out;
}

/** A horizontal bar: square where it starts at zero, a rounded data end. */
export function barPath(x: number, y: number, width: number, height: number, r = 4): string {
  if (width <= 0) return "";
  const radius = Math.min(r, width, height / 2);
  return [
    `M${x},${y}`,
    `H${x + width - radius}`,
    `Q${x + width},${y} ${x + width},${y + radius}`,
    `V${y + height - radius}`,
    `Q${x + width},${y + height} ${x + width - radius},${y + height}`,
    `H${x}`,
    "Z",
  ].join(" ");
}

const LABELS: Record<string, string> = {
  per_10k_residents: "Stories per 10,000 residents",
  published_by_outlets_based_here: "Published by outlets based here",
  desert_map: "Desert map",
  recent_weeks: "Recent weeks",
  main_topics: "Main topics",
  main_outlets: "Main outlets",
  civic_stories: "Stories on government or schools",
  made_of: "Made of",
};

function measureLabel(key: string): string {
  const label = LABELS[key] ?? key.replace(/_/g, " ");
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function cell(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") return value.toLocaleString();
  return String(value);
}

/**
 * The comparison's rows turned on their side: one row per measure, one column
 * per region, which reads far better than twelve columns across a chat bubble.
 * Null when the rows are not one per region, as when the answer also ran
 * another fetch; the plain table is shown then.
 */
export function sideBySide(
  rows: Record<string, unknown>[],
  regions: CompareRegion[],
): { measure: string; values: string[] }[] | null {
  if (rows.length !== regions.length) return null;
  if (rows.some((row, index) => row.place !== regions[index].name)) return null;
  const keys = Array.from(new Set(rows.flatMap((row) => Object.keys(row)))).filter(
    (key) => key !== "place",
  );
  return keys.map((key) => ({
    measure: measureLabel(key),
    values: rows.map((row) => cell(row[key])),
  }));
}
