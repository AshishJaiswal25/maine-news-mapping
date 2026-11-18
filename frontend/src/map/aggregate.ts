/**
 * Rolling town values up to counties.
 *
 * A county GEOID is the first five digits of every subdivision GEOID inside
 * it, so the rollup is a string slice rather than a spatial join. That is the
 * whole reason the project uses Census identifiers as its join key.
 *
 * The hard part is not the arithmetic, it is honesty about partial data. A
 * county with one surveyed town out of forty-eight must not render the same as
 * one that was surveyed completely, or the coarser view would quietly claim
 * more than the finer one supports. Counties are the unit external benchmarks
 * such as Medill publish at, so this is the view most likely to be compared
 * against someone else's numbers - and the one where overstating costs most.
 */

import type { District, Municipality, SurveyNote } from "../api/types";

export function countyGeoidOf(municipalityGeoid: string): string {
  return municipalityGeoid.slice(0, 5);
}

export interface CountyRollup {
  /** County GEOID to summed value, for counties with any data at all. */
  values: Record<string, number>;
  /** Counties where some municipalities have data and others do not. */
  partial: Set<string>;
  /** How many municipalities contributed, per county. For the popup. */
  contributing: Record<string, number>;
  /** Total municipalities per county, whether surveyed or not. */
  total: Record<string, number>;
}

/**
 * Sum town values into their counties.
 *
 * Sum rather than mean, because the values this carries are counts - outlets
 * covering a town - and a county's total outlet count is meaningful in a way
 * that an average per town is not.
 *
 * A county absent from `values` had no municipality with data, and the
 * renderer draws it as not surveyed. That is the same fall-through rule the
 * town view uses, applied one level up.
 */
export function rollUpToCounties(
  values: Record<string, number>,
  municipalities: Municipality[],
  note: SurveyNote,
): CountyRollup {
  const rollup: CountyRollup = {
    values: {},
    partial: new Set(),
    contributing: {},
    total: {},
  };

  // Nothing surveyed anywhere means no per-county claim is possible, whatever
  // a value map might happen to contain. Mirrors coverageFor's guard.
  const usable = note.completeness === "none" ? {} : values;

  for (const municipality of municipalities) {
    const county = countyGeoidOf(municipality.geoid);
    rollup.total[county] = (rollup.total[county] ?? 0) + 1;

    const value = usable[municipality.geoid];
    if (value === undefined) continue;

    rollup.values[county] = (rollup.values[county] ?? 0) + value;
    rollup.contributing[county] = (rollup.contributing[county] ?? 0) + 1;
  }

  for (const county of Object.keys(rollup.values)) {
    if ((rollup.contributing[county] ?? 0) < (rollup.total[county] ?? 0)) {
      rollup.partial.add(county);
    }
  }

  return rollup;
}

/**
 * Sum town values into legislative districts.
 *
 * Used only when an answer carries town values alone; the News map's own
 * district counts come from the server, which counts a story once per
 * district. A town split between districts is counted whole in each of them,
 * because a value about Portland cannot be divided between its wards. As with
 * counties, a district with some towns missing is marked partial.
 */
export function rollUpToDistricts(
  values: Record<string, number>,
  districts: District[],
  note: SurveyNote,
): CountyRollup {
  const rollup: CountyRollup = { values: {}, partial: new Set(), contributing: {}, total: {} };
  const usable = note.completeness === "none" ? {} : values;
  for (const district of districts) {
    rollup.total[district.id] = district.towns.length;
    for (const town of district.towns) {
      const value = usable[town.geoid];
      if (value === undefined) continue;
      rollup.values[district.id] = (rollup.values[district.id] ?? 0) + value;
      rollup.contributing[district.id] = (rollup.contributing[district.id] ?? 0) + 1;
    }
    const contributing = rollup.contributing[district.id] ?? 0;
    if (contributing > 0 && contributing < district.towns.length) rollup.partial.add(district.id);
  }
  return rollup;
}
