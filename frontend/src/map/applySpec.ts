/**
 * MapSpec to ArcGIS renderer.
 *
 * Every answer is a renderer swap, not a data reload. The layer holds 529
 * static polygons and their identities; what changes between messages is only
 * how they are symbolized. That is why nothing here touches the layer's
 * features, and why an answer costs a few kilobytes rather than 400.
 *
 * The mechanism is a unique-value renderer keyed on `geoid`. Maine has 529
 * subdivisions, so an exhaustive per-feature symbol list is small. Places with
 * no town government are not marked here; the "Unorganized territory" overlay
 * outlines them when the reader asks for it.
 *
 * Returns plain objects. The SDK autocasts them on assignment, so this file
 * imports nothing from ArcGIS and is testable in a plain Node process.
 */

import type {
  Chamber,
  DesertCategoryId,
  District,
  MapSpec,
  Municipality,
  SurveyNote,
} from "../api/types";
import { rollUpToCounties, rollUpToDistricts } from "./aggregate";
import { type DESERT_HIDDEN, desertCountySymbolFor, desertSymbolFor } from "./deserts";
import { isRegionMap, otherPlaceSymbol, regionSymbol, regionsAt } from "./regions";
import {
  type Symbol,
  countySymbolFor,
  coverageFor,
  gradedSymbolFor,
  symbolFor,
} from "./stateColouring";

export interface UniqueValueInfo {
  value: string;
  symbol: Symbol;
}

export interface UniqueValueRendererSpec {
  type: "unique-value";
  field: string;
  defaultSymbol: Symbol;
  uniqueValueInfos: UniqueValueInfo[];
}

/**
 * Build the renderer for one answer.
 *
 * The default symbol is "not surveyed" on purpose: any municipality the answer
 * says nothing about must fall through to "we have not looked here", never to
 * a neutral or empty fill that could be read as an absence of news.
 */
export function rendererFor(
  spec: MapSpec,
  municipalities: Municipality[],
  note: SurveyNote,
): UniqueValueRendererSpec {
  if (isRegionMap(spec)) return regionRenderer(regionsAt(spec, "town"));
  // A categorical map names each place's state directly; nothing is derived.
  const categories = spec.layer?.categories;
  if (spec.renderer?.type === "categories" && categories) {
    return {
      type: "unique-value",
      field: "geoid",
      defaultSymbol: symbolFor("not_surveyed"),
      uniqueValueInfos: Object.entries(categories).map(([geoid, category]) => ({
        value: geoid,
        symbol: desertSymbolFor(category as DesertCategoryId | typeof DESERT_HIDDEN),
      })),
    };
  }

  const values = spec.layer?.values ?? {};
  const breaks = spec.renderer?.breaks ?? [];
  const graded = spec.kind === "choropleth" && breaks.length > 0;
  const quiet = spec.renderer?.zero_style === "quiet";

  const uniqueValueInfos: UniqueValueInfo[] = [];

  for (const municipality of municipalities) {
    const coverage = coverageFor(municipality.geoid, values, note.completeness);

    // Towns we have nothing to say about are left to the default symbol, which
    // keeps the renderer small and makes the fall-through explicit.
    if (coverage === "not_surveyed") continue;

    const symbol =
      graded && coverage === "covered"
        ? gradedSymbolFor(values[municipality.geoid] ?? 0, breaks)
        : symbolFor(coverage, quiet);

    uniqueValueInfos.push({ value: municipality.geoid, symbol });
  }

  return {
    type: "unique-value",
    field: "geoid",
    defaultSymbol: symbolFor("not_surveyed"),
    uniqueValueInfos,
  };
}

/**
 * Build the renderer for the county view.
 *
 * Town values are summed into their counties first. A county nobody surveyed
 * falls through to the default "not surveyed" symbol, exactly as an unsurveyed
 * town does; a county surveyed only in part keeps its value but gains an amber
 * outline, so the coarser view never claims more completeness than the finer
 * one supports.
 */
export function countyRendererFor(
  spec: MapSpec,
  municipalities: Municipality[],
  note: SurveyNote,
): UniqueValueRendererSpec {
  if (isRegionMap(spec)) return regionRenderer(regionsAt(spec, "county"));
  // The desert map's counties are a share of residents, on its own ramp. A
  // county the index cannot see is absent and falls through to the hatch.
  if (spec.renderer?.ramp === "desert") {
    const breaks = spec.renderer.county_breaks ?? [];
    return {
      type: "unique-value",
      field: "geoid",
      defaultSymbol: countySymbolFor("not_surveyed", 0, breaks, false),
      uniqueValueInfos: Object.entries(spec.layer?.county_values ?? {}).map(
        ([county, share]) => ({ value: county, symbol: desertCountySymbolFor(share, breaks) }),
      ),
    };
  }

  // A source that computed its own county values is trusted over a town sum:
  // a story about two towns in one county is one county story, not two.
  const direct = spec.layer?.county_values;
  const rollup = direct
    ? { values: direct, partial: new Set<string>() }
    : rollUpToCounties(spec.layer?.values ?? {}, municipalities, note);
  const breaks = (direct ? spec.renderer?.county_breaks : undefined) ?? spec.renderer?.breaks ?? [];
  return areaRenderer(spec, rollup.values, rollup.partial, breaks);
}

/**
 * Build the renderer for one chamber's districts.
 *
 * The same rules as counties: the desert map shades a share of residents,
 * the server's own district counts are trusted over a sum of towns, and a
 * district nobody surveyed falls through to "not surveyed".
 */
export function districtRendererFor(
  spec: MapSpec,
  chamber: Chamber,
  districts: District[],
  note: SurveyNote,
): UniqueValueRendererSpec {
  if (isRegionMap(spec)) return regionRenderer(regionsAt(spec, chamber));
  const direct = spec.layer?.district_values?.[chamber];
  if (spec.renderer?.ramp === "desert") {
    const breaks = spec.renderer.county_breaks ?? [];
    return {
      type: "unique-value",
      field: "geoid",
      defaultSymbol: countySymbolFor("not_surveyed", 0, breaks, false),
      uniqueValueInfos: Object.entries(direct ?? {}).map(([district, share]) => ({
        value: district,
        symbol: desertCountySymbolFor(share, breaks),
      })),
    };
  }

  const rollup = direct
    ? { values: direct, partial: new Set<string>() }
    : rollUpToDistricts(spec.layer?.values ?? {}, districts, note);
  const breaks =
    (direct ? spec.renderer?.district_breaks?.[chamber] : undefined) ?? spec.renderer?.breaks ?? [];
  return areaRenderer(spec, rollup.values, rollup.partial, breaks);
}

/**
 * A comparison map: each region in its colour, every other place quiet.
 *
 * The others fall to a measured quiet grey, not the "not surveyed" hatch:
 * they were counted like every place, the question just did not ask about them.
 */
function regionRenderer(regions: Record<string, string>): UniqueValueRendererSpec {
  return {
    type: "unique-value",
    field: "geoid",
    defaultSymbol: otherPlaceSymbol(),
    uniqueValueInfos: Object.entries(regions).map(([unit, key]) => ({
      value: unit,
      symbol: regionSymbol(key),
    })),
  };
}

/** A county or district renderer from values already summed to that unit. */
function areaRenderer(
  spec: MapSpec,
  values: Record<string, number>,
  partial: Set<string>,
  breaks: number[],
): UniqueValueRendererSpec {
  const uniqueValueInfos: UniqueValueInfo[] = Object.entries(values).map(([area, value]) => ({
    value: area,
    symbol: countySymbolFor(
      value > 0 ? "covered" : "none_found",
      value,
      breaks,
      partial.has(area),
      spec.renderer?.zero_style === "quiet",
    ),
  }));

  return {
    type: "unique-value",
    field: "geoid",
    defaultSymbol: countySymbolFor("not_surveyed", 0, breaks, false),
    uniqueValueInfos,
  };
}

/**
 * Whether this answer has anything to draw.
 *
 * A spec marked ready but carrying no values would render as a uniformly
 * unsurveyed state - honest, but indistinguishable from an error. The caller
 * shows `spec.reason` instead, which is why that field is required whenever a
 * spec is unavailable.
 */
export function hasMapContent(spec: MapSpec): boolean {
  if (spec.status !== "ready") return false;
  if (spec.kind !== "choropleth" && spec.kind !== "points") return false;
  if (isRegionMap(spec)) {
    return (["town", "county", "house", "senate"] as const).some(
      (level) => Object.keys(regionsAt(spec, level)).length > 0,
    );
  }
  return Object.keys(spec.layer?.values ?? {}).length > 0;
}
