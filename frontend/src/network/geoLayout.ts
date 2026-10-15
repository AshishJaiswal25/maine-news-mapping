/**
 * Where each node of the coverage network sits on the map view.
 *
 * Places sit at their Census interior point, which is guaranteed to fall
 * inside the boundary, so a town's dot is always on the town. Counties sit at
 * their own interior point. Outlets sit at their home town; when several share
 * one (Bangor has five), they are spread on a small ring around it so each can
 * be hovered. An outlet with no recorded home town is placed offshore, where
 * nothing else is, and the legend says why.
 *
 * Pure, so the layout is testable without a canvas.
 */

import type { County, Municipality } from "../api/types";
import type { BuiltGraph } from "./graph";

/** [longitude, latitude] */
export type LonLat = [number, number];

/** In the Gulf of Maine, south-east of Portland: clear of every boundary. */
export const OFFSHORE: LonLat = [-68.9, 43.35];

/** Ring radius in degrees for outlets that share a home town. */
const RING = 0.16;

export function geoPositions(
  graph: BuiltGraph,
  municipalities: Municipality[],
  counties: County[],
): Map<string, LonLat> {
  const town = new Map(municipalities.map((m) => [m.geoid, [m.longitude, m.latitude] as LonLat]));
  const county = new Map(counties.map((c) => [c.geoid, [c.longitude, c.latitude] as LonLat]));
  const positions = new Map<string, LonLat>();

  for (const node of graph.nodes) {
    if (node.kind === "outlet" || !node.place) continue;
    const at = node.place.kind === "county" ? county.get(node.place.geoid) : town.get(node.place.geoid);
    if (at) positions.set(node.id, at);
  }

  // Outlets, grouped by home so a shared home gets a ring, not a stack.
  const byHome = new Map<string, string[]>();
  const homeless: string[] = [];
  for (const node of graph.nodes) {
    if (node.kind !== "outlet" || !node.outlet) continue;
    const home = node.outlet.home_geoid;
    if (home && town.has(home)) byHome.set(home, [...(byHome.get(home) ?? []), node.id]);
    else homeless.push(node.id);
  }
  for (const [home, ids] of byHome) {
    const [lon, lat] = town.get(home)!;
    ids.sort().forEach((id, index) => {
      if (ids.length === 1) {
        positions.set(id, [lon, lat]);
        return;
      }
      const angle = (2 * Math.PI * index) / ids.length - Math.PI / 2;
      // Longitude degrees are shorter at Maine's latitude; widen to keep a circle.
      positions.set(id, [lon + (RING * Math.cos(angle)) / 0.71, lat + RING * Math.sin(angle)]);
    });
  }
  homeless.sort().forEach((id, index) => {
    positions.set(id, [OFFSHORE[0] + index * 0.25, OFFSHORE[1]]);
  });

  return positions;
}
