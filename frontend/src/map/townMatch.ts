/**
 * Finding a town by name, for the search box on the News map.
 *
 * Names are the ones the map shows ("Portland", "Lincoln plantation"), each
 * with its county so two places of the same name stay tell-apart in the list.
 * Kept free of React and ArcGIS so the ranking can be tested on its own.
 */

import type { Municipality } from "../api/types";
import { displayNames } from "./names";

export interface TownOption {
  geoid: string;
  name: string;
  /** County name without "County", or empty when the county is unknown. */
  county: string;
}

/** Lowercase, accents and punctuation dropped: "Isle au Haut" ~ "isle-au-haut". */
export function fold(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

/** Every town as a search option, alphabetical. County GEOIDs are "23" + FIPS. */
export function townOptions(
  municipalities: Municipality[],
  countyNames: Record<string, string>,
): TownOption[] {
  const names = displayNames(municipalities);
  return municipalities
    .map((m) => ({
      geoid: m.geoid,
      name: names[m.geoid] ?? m.name,
      county: countyNames[`23${m.county_fips}`] ?? "",
    }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/**
 * Towns matching a query, best first: names that start with it, then names
 * with a word that starts with it ("Elizabeth" finds Cape Elizabeth), then
 * names that merely contain it. Ties keep alphabetical order.
 */
export function matchTowns(options: TownOption[], query: string, limit = 8): TownOption[] {
  const q = fold(query);
  if (!q) return [];
  const ranked: { option: TownOption; rank: number }[] = [];
  for (const option of options) {
    const name = fold(option.name);
    const rank = name.startsWith(q) ? 0 : ` ${name}`.includes(` ${q}`) ? 1 : name.includes(q) ? 2 : -1;
    if (rank >= 0) ranked.push({ option, rank });
  }
  return ranked
    .sort((a, b) => a.rank - b.rank)
    .slice(0, limit)
    .map((entry) => entry.option);
}
