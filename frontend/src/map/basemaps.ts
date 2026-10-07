/**
 * Basemap choices that need no credential.
 *
 * Esri's *vector* basemaps require an API key, but its cached tile services on
 * services.arcgisonline.com do not, and those are what these use. The
 * `copyright` strings below are licence conditions rather than captions.
 *
 * CARTO was the obvious candidate and is deliberately absent: its tiles now
 * require a key, and it signals that by returning HTTP 200 with a watermarked
 * image reading "API KEY REQUIRED". Status codes do not catch that - only
 * looking at the rendered map does.
 *
 * "Light" is the default rather than a styling preference. A choropleth read
 * against a busy street map is genuinely harder to interpret, because the
 * basemap competes with the data for the same visual channel, and a near-grey
 * background is the standard cartographic answer.
 *
 * Note the tile coordinate order. Esri templates are {level}/{row}/{col};
 * OpenStreetMap is {level}/{col}/{row}. Swapping them silently yields a map of
 * the wrong part of the world.
 */

const ESRI = "https://services.arcgisonline.com/ArcGIS/rest/services";
const ESRI_ATTRIBUTION = "Esri, HERE, Garmin, © OpenStreetMap contributors";

export interface BasemapOption {
  id: string;
  label: string;
  /** Drawn bottom-first. A second entry is usually a labels overlay. */
  urls: string[];
  copyright: string;
  /** When this one is the right choice. */
  note: string;
}

export const BASEMAPS: BasemapOption[] = [
  {
    id: "light",
    label: "Light",
    urls: [
      `${ESRI}/Canvas/World_Light_Gray_Base/MapServer/tile/{level}/{row}/{col}`,
      `${ESRI}/Canvas/World_Light_Gray_Reference/MapServer/tile/{level}/{row}/{col}`,
    ],
    copyright: ESRI_ATTRIBUTION,
    note: "Muted background. Best for reading the data colours.",
  },
  {
    id: "streets",
    label: "Streets",
    urls: ["https://tile.openstreetmap.org/{level}/{col}/{row}.png"],
    copyright: "© OpenStreetMap contributors",
    note: "Roads and place names, for locating a specific town.",
  },
  {
    id: "topographic",
    label: "Terrain",
    urls: [`${ESRI}/World_Topo_Map/MapServer/tile/{level}/{row}/{col}`],
    copyright: ESRI_ATTRIBUTION,
    note: "Relief and water. Shows why some towns are remote.",
  },
  {
    id: "imagery",
    label: "Satellite",
    urls: [
      `${ESRI}/World_Imagery/MapServer/tile/{level}/{row}/{col}`,
      `${ESRI}/Reference/World_Boundaries_and_Places/MapServer/tile/{level}/{row}/{col}`,
    ],
    copyright: `${ESRI_ATTRIBUTION}, Maxar, Earthstar Geographics`,
    note: "Aerial imagery, for context on land use and settlement.",
  },
];

export const DEFAULT_BASEMAP = BASEMAPS[0];

export function basemapById(id: string): BasemapOption {
  return BASEMAPS.find((b) => b.id === id) ?? DEFAULT_BASEMAP;
}
