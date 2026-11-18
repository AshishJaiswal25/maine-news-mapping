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

import type { District, Municipality } from "../api/types";

export function displayNames(municipalities: Municipality[]): Record<string, string> {
  const counts = new Map<string, number>();
  for (const m of municipalities) counts.set(m.name, (counts.get(m.name) ?? 0) + 1);
  return Object.fromEntries(
    municipalities.map((m) => [m.geoid, (counts.get(m.name) ?? 0) > 1 ? m.full_name : m.name]),
  );
}

/**
 * A district's towns, as the hover label and the panel name them: "Bangor,
 * Brewer (part)", most residents first, and "+ 4 more" past `max`. "(part)"
 * marks a town split between districts, whose stories count in each.
 */
export function districtTowns(
  district: District,
  names: Record<string, string>,
  max = 3,
): string {
  const shown = district.towns.slice(0, max).map((town) => {
    const name = names[town.geoid] ?? town.geoid;
    return town.share < 1 ? `${name} (part)` : name;
  });
  const more = district.towns.length - shown.length;
  return more > 0 ? `${shown.join(", ")} + ${more} more` : shown.join(", ");
}
