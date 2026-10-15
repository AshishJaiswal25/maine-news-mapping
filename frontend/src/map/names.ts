/**
 * The names a reader sees: "Portland", not "Portland city".
 *
 * The municipal form is kept only where two subdivisions share a bare name
 * (Lincoln town and Lincoln plantation, Rangeley town and Rangeley
 * plantation), so they stay tell-apart. Counties drop "County" in the county
 * view, where nothing else is on screen; lists that mix towns and counties
 * keep it, because ten counties share a town's name.
 *
 * Mirrors display_names() in src/geo/gazetteer.py.
 */

import type { Municipality } from "../api/types";

export function displayNames(municipalities: Municipality[]): Record<string, string> {
  const counts = new Map<string, number>();
  for (const m of municipalities) counts.set(m.name, (counts.get(m.name) ?? 0) + 1);
  return Object.fromEntries(
    municipalities.map((m) => [m.geoid, (counts.get(m.name) ?? 0) > 1 ? m.full_name : m.name]),
  );
}
