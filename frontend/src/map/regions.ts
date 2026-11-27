/**
 * A comparison's regions: one colour each, on the map and in every chart.
 *
 * A region's colour comes from its key, never from where it sits in a list,
 * so a region keeps its colour wherever it is drawn: "r1" is the first place
 * the question named, "r2" the second. All of Maine as a baseline is "maine"
 * and takes a neutral grey, so it reads as the reference rather than as one
 * more place.
 *
 * The four colours were checked as a set with every pair in play, as a map
 * needs (any region can sit beside any other): each pair stays apart in
 * normal vision and under each colour-vision deficiency, against both the
 * white panel and the light grey of the places around them. The aqua sits
 * below 3:1 against white, so every region is also named, in the legend, the
 * chart labels and the tables.
 *
 * Kept free of ArcGIS imports, like stateColouring, so it is testable in Node.
 */

import type { MapLevel, MapSpec } from "../api/types";
import { COLOURS, type LegendEntry, type Symbol } from "./stateColouring";

export const REGION_COLOURS = ["#2a78d6", "#eb6834", "#1baf7a", "#4a3aa7"] as const;
/** All of Maine, when a place is set against it. Never drawn on the map. */
export const BASELINE_COLOUR = "#8a8781";
export const BASELINE_KEY = "maine";

export function regionColour(key: string): string {
  const match = /^r(\d+)$/.exec(key);
  if (!match) return BASELINE_COLOUR;
  const index = Number(match[1]) - 1;
  return REGION_COLOURS[((index % REGION_COLOURS.length) + REGION_COLOURS.length) % REGION_COLOURS.length];
}

export function regionSymbol(key: string): Symbol {
  return {
    type: "simple-fill",
    color: regionColour(key),
    outline: { color: COLOURS.fillGap, width: 0.6 },
  };
}

/** The places outside every region: present and measured, just not asked about. */
export function otherPlaceSymbol(): Symbol {
  return {
    type: "simple-fill",
    color: COLOURS.quietZero,
    outline: { color: COLOURS.quietOutline, width: 0.4 },
  };
}

/** Which region each unit of this level belongs to. */
export function regionsAt(spec: MapSpec, level: MapLevel): Record<string, string> {
  if (level === "town") return spec.layer?.categories ?? {};
  if (level === "county") return spec.layer?.county_categories ?? {};
  return spec.layer?.district_categories?.[level] ?? {};
}

export function isRegionMap(spec: MapSpec): boolean {
  return spec.renderer?.type === "regions";
}

/**
 * The legend: each region drawn at this level, in the question's order, then
 * the places around them. A region with nothing at this level (a town, on
 * the county map) is named with where to see it, so it never just vanishes.
 */
export function regionLegend(spec: MapSpec, level: MapLevel): LegendEntry[] {
  const drawn = new Set(Object.values(regionsAt(spec, level)));
  const entries: LegendEntry[] = (spec.regions ?? []).map((region) => ({
    label: drawn.has(region.key) ? region.name : `${region.name} (on the town map)`,
    swatch: regionColour(region.key),
    hatched: false,
  }));
  entries.push({ label: "other places", swatch: COLOURS.quietZero, hatched: false });
  return entries;
}
