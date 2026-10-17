/**
 * Zooming the Network tab's map to one town.
 *
 * Plain GeoJSON arithmetic, kept apart from ECharts so it can be tested on its
 * own. ECharts takes a geo centre in longitude and latitude, and a zoom where 1
 * is the whole map as first drawn.
 */

/** A town to zoom to. `at` makes picking the same town again zoom again. */
export interface MapFocus {
  geoid: string;
  at: number;
}

type Box = [number, number, number, number];

/** [west, south, east, north] of GeoJSON coordinates, nested to any depth. */
function extendBox(coordinates: unknown, box: Box): Box {
  if (!Array.isArray(coordinates)) return box;
  if (typeof coordinates[0] === "number") {
    const [x, y] = coordinates as number[];
    return [Math.min(box[0], x), Math.min(box[1], y), Math.max(box[2], x), Math.max(box[3], y)];
  }
  return coordinates.reduce((acc: Box, part) => extendBox(part, acc), box);
}

const EMPTY_BOX: Box = [Infinity, Infinity, -Infinity, -Infinity];

/** The map's own zoom limit. */
export const MAX_ZOOM = 14;

/**
 * Where the map should look to show one town: its centre, and a zoom at which
 * it fills about a third of the view, so its neighbours say where it is.
 * Zoom 1 is the whole state, as the map first draws it.
 */
export function focusView(
  boundaries: unknown,
  geoid: string,
): { center: [number, number]; zoom: number } | null {
  type Feature = { properties?: { geoid?: string }; geometry?: { coordinates?: unknown } };
  const features = (boundaries as { features?: Feature[] } | null)?.features ?? [];
  const feature = features.find((f) => f.properties?.geoid === geoid);
  if (!feature?.geometry) return null;
  const state = features.reduce((box, f) => extendBox(f.geometry?.coordinates, box), EMPTY_BOX);
  const [w, s, e, n] = extendBox(feature.geometry.coordinates, EMPTY_BOX);
  if (!Number.isFinite(w)) return null;
  const room = 3;
  const zoom = Math.min(
    (state[2] - state[0]) / Math.max((e - w) * room, 1e-6),
    (state[3] - state[1]) / Math.max((n - s) * room, 1e-6),
  );
  return { center: [(w + e) / 2, (s + n) / 2], zoom: Math.min(Math.max(zoom, 1), MAX_ZOOM) };
}
