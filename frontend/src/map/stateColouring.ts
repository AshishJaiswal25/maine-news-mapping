/**
 * The three-state rule, and the symbols that express it.
 *
 * This is the most consequential file in the interface. A town is in exactly
 * one of three states, and the third must never be mistakable for the second:
 *
 *   covered       outlets cover this town
 *   none_found    we surveyed here and found nothing - a finding
 *   not_surveyed  we have not looked - not a finding, and no claim at all
 *
 * "Not surveyed" is drawn as a hatch rather than a pale fill, deliberately.
 * A light shade on a sequential ramp reads as "almost no coverage", which is
 * precisely the false claim the whole design exists to prevent. A hatch is not
 * on the ramp at all, so it cannot be misread as a low value.
 *
 * Kept free of any ArcGIS import so it can be tested without a browser. The
 * SDK autocasts these plain objects when they are assigned to layer.renderer.
 */

import type { MapSpec, Municipality, SurveyNote } from "../api/types";

export type Coverage = "covered" | "none_found" | "not_surveyed";

/**
 * Colourblind-safe. Blue for presence; solid mid grey for a confirmed absence;
 * light hatched grey for unknown. The two greys differ in both lightness and
 * pattern, so "none found" and "not surveyed" never read as the same state.
 */
export const COLOURS = {
  covered: "#2b8cbe",
  noneFound: "#8a8781",
  notSurveyed: "#bdbdbd",
  outline: "#6e6e6e",
  ungovernedOutline: "#4a4a4a",
  // A county where only some municipalities were surveyed. Amber outline
  // rather than a different fill, so the value still reads on the ramp while
  // the incompleteness stays visible.
  partialOutline: "#d98800",
  // A measured zero on a map where zero is ordinary rather than alarming (the
  // news map, where most towns have no story in any given week). Warm neutral
  // grey, so the coloured places carry the eye instead of the empty ones.
  quietZero: "#f0efec",
  quietOutline: "#d4d1ca",
  // Thin surface-coloured border between graded fills, so adjacent towns in
  // the same class still read as separate shapes.
  fillGap: "#ffffff",
} as const;

/**
 * Sequential ramp for graded counts, light to dark: one hue (blue), steps
 * 300-700 of the reference palette. Validated as an ordinal ramp against the
 * quiet-zero grey - monotone lightness, visible step gaps, and the lightest
 * step clears 2:1 so a town with a single story never blends into one with none.
 */
export const RAMP = ["#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"] as const;

export interface Symbol {
  type: "simple-fill";
  color: string | number[];
  style?: string;
  outline: { color: string; width: number; style?: string };
}

/**
 * Which state a municipality is in.
 *
 * Absence from `values` means not surveyed, never zero coverage. The API sends
 * a GEOID only when it has something to say about it, so "missing" and
 * "measured as zero" are different inputs and must stay different outputs.
 */
export function coverageFor(
  geoid: string,
  values: Record<string, number>,
  completeness: SurveyNote["completeness"],
): Coverage {
  // Nothing surveyed anywhere: no per-town claim is possible, whatever a value
  // map might happen to contain.
  if (completeness === "none") return "not_surveyed";

  const value = values[geoid];
  if (value === undefined) return "not_surveyed";
  return value > 0 ? "covered" : "none_found";
}

/**
 * Places with no municipal government get a distinct outline.
 *
 * Maine's unorganized territories and gores have no selectboard, no town
 * meeting, and no budget hearing to report on, so they will always rank as
 * extreme deserts for structural reasons. Marking them keeps that visible as a
 * fact about Maine's organisation rather than about journalism.
 */
export function isGoverned(muniType: Municipality["muni_type"]): boolean {
  return muniType !== "unorganized" && muniType !== "gore";
}

function outlineFor(governed: boolean, partial = false) {
  if (partial) return { color: COLOURS.partialOutline, width: 1.6 };
  return governed
    ? { color: COLOURS.outline, width: 0.5 }
    : { color: COLOURS.ungovernedOutline, width: 1.2, style: "dash" };
}

/** The fill and outline for a measured zero, alarming or quiet. */
function zeroSymbol(governed: boolean, quiet: boolean, partial = false): Symbol {
  if (!quiet) {
    return {
      type: "simple-fill",
      color: COLOURS.noneFound,
      outline: outlineFor(governed, partial),
    };
  }
  return {
    type: "simple-fill",
    color: COLOURS.quietZero,
    outline:
      governed && !partial
        ? { color: COLOURS.quietOutline, width: 0.4 }
        : outlineFor(governed, partial),
  };
}

/** Outline for a graded fill: a surface-coloured gap, unless a state needs marking. */
function gradedOutline(governed: boolean, partial = false) {
  return governed && !partial
    ? { color: COLOURS.fillGap, width: 0.6 }
    : outlineFor(governed, partial);
}

/** Symbol for a county, whose only extra state is partial survey coverage. */
export function countySymbolFor(
  coverage: Coverage,
  value: number,
  breaks: number[],
  partial: boolean,
  quiet = false,
): Symbol {
  if (coverage === "not_surveyed") {
    return {
      type: "simple-fill",
      color: COLOURS.notSurveyed,
      style: "forward-diagonal",
      outline: outlineFor(true, false),
    };
  }
  if (coverage === "none_found") return zeroSymbol(true, quiet, partial);
  if (breaks.length > 0) {
    return {
      type: "simple-fill",
      color: rampColourFor(value, breaks),
      outline: gradedOutline(true, partial),
    };
  }
  return { type: "simple-fill", color: COLOURS.covered, outline: outlineFor(true, partial) };
}

/** The symbol for a town in a given state. */
export function symbolFor(coverage: Coverage, governed: boolean, quiet = false): Symbol {
  if (coverage === "not_surveyed") {
    return {
      type: "simple-fill",
      color: COLOURS.notSurveyed,
      style: "forward-diagonal",
      outline: outlineFor(governed),
    };
  }
  if (coverage === "none_found") return zeroSymbol(governed, quiet);
  return { type: "simple-fill", color: COLOURS.covered, outline: outlineFor(governed) };
}

/** The ramp colour for a value, given ascending class-break upper bounds. */
export function rampColourFor(value: number, breaks: number[]): string {
  if (breaks.length === 0) return RAMP[RAMP.length - 1];
  const index = breaks.findIndex((upper) => value <= upper);
  const slot = index === -1 ? breaks.length : index;
  return RAMP[Math.min(slot, RAMP.length - 1)];
}

/** Graded symbol for a choropleth, where a value's magnitude carries meaning. */
export function gradedSymbolFor(value: number, breaks: number[], governed: boolean): Symbol {
  return {
    type: "simple-fill",
    color: rampColourFor(value, breaks),
    outline: gradedOutline(governed),
  };
}

export interface LegendEntry {
  label: string;
  swatch: string;
  hatched: boolean;
}

/**
 * Legend entries, derived from the same rule the map draws with.
 *
 * Built here rather than written as copy in the component, so a change to the
 * colouring cannot leave the legend describing the previous behaviour.
 */
export function legendFor(spec: MapSpec, level: "town" | "county" = "town"): LegendEntry[] {
  // A map that brings its own legend (the desert categories) uses it as given.
  const ready = level === "county" ? spec.legend?.county_entries : spec.legend?.entries;
  if (ready) return ready;

  const breaks =
    (level === "county" && spec.layer?.county_values ? spec.renderer?.county_breaks : undefined) ??
    spec.renderer?.breaks ??
    [];
  const zeroLabel = spec.legend?.zero_label ?? "no coverage found";
  const zeroSwatch = spec.renderer?.zero_style === "quiet" ? COLOURS.quietZero : COLOURS.noneFound;
  const complete = spec.legend?.complete ?? false;

  if (spec.kind === "choropleth" && breaks.length > 0) {
    const entries: LegendEntry[] = [];
    const seen = new Set<string>();

    // Buckets are derived by calling the same function the renderer calls,
    // rather than by indexing RAMP in parallel. Parallel indexing is how a
    // legend ends up describing the previous behaviour after a colouring
    // change; there is a test pinning that these two agree.
    //
    // Only positive bounds appear. A town measured at zero is drawn as a
    // confirmed absence, not as the bottom of the ramp, so it gets its own
    // entry below rather than a pale swatch that reads as "nearly none".
    for (const upper of breaks.filter((bound) => bound > 0)) {
      const swatch = rampColourFor(upper, breaks);
      if (seen.has(swatch)) continue;
      seen.add(swatch);
      entries.push({ label: `up to ${upper}`, swatch, hatched: false });
    }

    const top = breaks[breaks.length - 1];
    const above = rampColourFor(top + 1, breaks);
    if (!seen.has(above)) {
      entries.push({ label: `more than ${top}`, swatch: above, hatched: false });
    }

    entries.push({ label: zeroLabel, swatch: zeroSwatch, hatched: false });
    if (!complete) {
      entries.push({ label: "not surveyed", swatch: COLOURS.notSurveyed, hatched: true });
    }
    return entries;
  }

  const entries: LegendEntry[] = [
    { label: "covered", swatch: COLOURS.covered, hatched: false },
    { label: zeroLabel, swatch: zeroSwatch, hatched: false },
  ];
  if (!complete) {
    entries.push({ label: "not surveyed", swatch: COLOURS.notSurveyed, hatched: true });
  }
  return entries;
}
