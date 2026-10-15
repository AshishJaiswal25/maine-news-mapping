/**
 * The desert map: categories to symbols, legend and MapSpec.
 *
 * The four on-scale categories are ordered from covered to news desert, so
 * they run from the coverage blue the other views use to an orange for the
 * gap. The palette was validated as a set: every pair stays apart under each
 * colour-vision deficiency, and the light middle steps are relieved by the
 * category list in the side panel, which carries the same counts as text.
 *
 * The three off-scale categories carry no hue on purpose. "Can't tell" is the
 * same hatch the registry map uses for "not surveyed", because it makes the
 * same claim: we cannot see this place, so we say nothing about it. Places
 * with no town government and tribal nations are told apart by outline.
 *
 * Kept free of ArcGIS imports, like stateColouring, so it is testable in Node.
 */

import type { DesertCategoryId, MapSpec, NewsDeserts } from "../api/types";
import { COLOURS, type LegendEntry, type Symbol } from "./stateColouring";

export const DESERT_COLOURS: Record<DesertCategoryId, string> = {
  covered: "#1c5cab",
  thin: "#6da7ec",
  civic_desert: "#eb8a3e",
  news_desert: "#a8380f",
  cant_tell: COLOURS.notSurveyed,
  no_government: COLOURS.quietZero,
  tribal: "#ddd6c8",
};

/** County shading: share of residents in a desert, light to dark orange. */
export const DESERT_RAMP = ["#fbd3b0", "#f5ad72", "#eb8a3e", "#c9601f", "#a8380f"] as const;

export function desertSymbolFor(category: DesertCategoryId): Symbol {
  const colour = DESERT_COLOURS[category];
  switch (category) {
    case "cant_tell":
      return {
        type: "simple-fill",
        color: colour,
        style: "forward-diagonal",
        outline: { color: COLOURS.outline, width: 0.5 },
      };
    case "no_government":
      return {
        type: "simple-fill",
        color: colour,
        outline: { color: COLOURS.ungovernedOutline, width: 1.2, style: "dash" },
      };
    case "tribal":
      return { type: "simple-fill", color: colour, outline: { color: "#6f6553", width: 1.4 } };
    default:
      return { type: "simple-fill", color: colour, outline: { color: COLOURS.fillGap, width: 0.6 } };
  }
}

/** The ramp colour for a county's desert share, given ascending upper bounds. */
export function desertRampColourFor(value: number, breaks: number[]): string {
  const index = breaks.findIndex((upper) => value <= upper);
  const slot = index === -1 ? breaks.length - 1 : index;
  return DESERT_RAMP[Math.min(Math.max(slot, 0), DESERT_RAMP.length - 1)];
}

export function desertCountySymbolFor(value: number, breaks: number[]): Symbol {
  return {
    type: "simple-fill",
    color: desertRampColourFor(value, breaks),
    outline: { color: COLOURS.fillGap, width: 0.8 },
  };
}

/** Town legend: every category that appears, in the API's order. */
export function desertLegend(deserts: NewsDeserts): LegendEntry[] {
  return deserts.categories
    .filter((category) => category.places > 0)
    .map((category) => ({
      label: category.label,
      swatch: DESERT_COLOURS[category.id],
      hatched: category.id === "cant_tell",
    }));
}

/** County legend: the share ramp, plus the counties the index cannot see. */
export function desertCountyLegend(deserts: NewsDeserts): LegendEntry[] {
  const entries: LegendEntry[] = deserts.county_breaks.map((upper, index) => ({
    label:
      index === 0
        ? `up to ${upper}% of residents in deserts`
        : `${deserts.county_breaks[index - 1]}–${upper}%`,
    swatch: desertRampColourFor(upper, deserts.county_breaks),
    hatched: false,
  }));
  if (deserts.blind_counties.length > 0) {
    entries.push({
      label: "can't tell (no local outlet indexed)",
      swatch: COLOURS.notSurveyed,
      hatched: true,
    });
  }
  return entries;
}

/** The desert payload as the MapSpec the map already knows how to draw. */
export function desertSpec(deserts: NewsDeserts): MapSpec {
  const categories = Object.fromEntries(
    Object.entries(deserts.places).map(([geoid, place]) => [geoid, place.category]),
  );
  // Values exist so the spec counts as drawable; the categories decide the fill.
  const values = Object.fromEntries(
    Object.entries(deserts.places).map(([geoid, place]) => [geoid, place.civic]),
  );
  const title = "News deserts";
  return {
    status: "ready",
    kind: "choropleth",
    reason: null,
    title,
    basemap: "",
    extent: "maine",
    layer: {
      mode: "value_join",
      feature_service_url: null,
      definition_expression: null,
      join_key: "geoid",
      values,
      county_values: deserts.county_values,
      categories,
      geojson: null,
    },
    renderer: {
      type: "categories",
      field: "geoid",
      breaks: [],
      county_breaks: deserts.county_breaks,
      zero_style: "quiet",
      ramp: "desert",
    },
    legend: {
      title,
      show: true,
      complete: true,
      entries: desertLegend(deserts),
      county_entries: desertCountyLegend(deserts),
    },
    popup: { title_field: null, fields: [] },
    label_field: null,
    value_field: null,
    caption: null,
  };
}
