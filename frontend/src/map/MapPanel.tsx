/**
 * The map. Mounted once, never remounted.
 *
 * Boundaries load a single time and stay. Each answer assigns a new renderer,
 * which is why switching between answers is instant and why the view's zoom and
 * centre survive - both live on the MapView, not the layer.
 *
 * The GeoJSON is merged with the municipality attribute rows before the layer
 * is built, because boundaries.geojson carries only a GEOID per feature. Without
 * that merge the map could not label a town or tell one from an unorganized
 * territory, which are both things the interface has to render.
 */

import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
// Aliased: the SDK's default export would otherwise shadow the built-in Map,
// which is used below to index municipalities by GEOID.
import ArcGISMap from "@arcgis/core/Map";
import MapView from "@arcgis/core/views/MapView";
import GeoJSONLayer from "@arcgis/core/layers/GeoJSONLayer";
import esriConfig from "@arcgis/core/config";
import Graphic from "@arcgis/core/Graphic";
import Extent from "@arcgis/core/geometry/Extent";
import type Geometry from "@arcgis/core/geometry/Geometry";
import type Polygon from "@arcgis/core/geometry/Polygon";
import Basemap from "@arcgis/core/Basemap";
import WebTileLayer from "@arcgis/core/layers/WebTileLayer";

import { boundariesUrl, fetchCounties, fetchMunicipalities } from "../api/client";
import type { County, MapSpec, Municipality, SelectedPlace, SurveyNote } from "../api/types";
import { prefersLessMotion } from "../motion";
import { countyRendererFor, rendererFor } from "./applySpec";
import { type BasemapOption, basemapById } from "./basemaps";
import { DEFAULT_LAYER_STATE, type LayerState, LayersPanel } from "./LayersPanel";
import { displayNames } from "./names";
import { COLOURS, legendFor, symbolFor } from "./stateColouring";
import { TownSearch } from "./TownSearch";
import { type TownOption, townOptions } from "./townMatch";

// The SDK loads icons and styles from here. Left unset, widgets render
// unstyled, which looks like a broken build rather than a missing setting.
esriConfig.assetsPath = "https://js.arcgis.com/4.34/@arcgis/core/assets";

/** A basemap may stack several tile layers, e.g. a grey base plus labels. */
function buildBasemap(choice: BasemapOption): Basemap {
  return new Basemap({
    baseLayers: choice.urls.map(
      (urlTemplate) => new WebTileLayer({ urlTemplate, copyright: choice.copyright }),
    ),
  });
}

// The searched town's outline: dark ink over a white halo, so it reads on
// every fill from the palest grey to the darkest blue.
const FOUND_OUTLINES = [
  { color: "#ffffff", width: 4.5 },
  { color: "#16181d", width: 2 },
];

const RIPPLE = { rings: 2, gapMs: 380, durationMs: 1300, fromPx: 10, toPx: 110 };

/**
 * A ring at `t` (0 to 1) of its life: growing, thinning and fading as it goes.
 * Each ring is a white band under a dark core, like the outline, so it reads
 * on the palest and the darkest fills alike.
 */
function ringSymbol(t: number, layer: "halo" | "core") {
  const eased = 1 - (1 - t) ** 3;
  const fade = 1 - t;
  return {
    type: "simple-marker",
    style: "circle",
    size: RIPPLE.fromPx + (RIPPLE.toPx - RIPPLE.fromPx) * eased,
    color: [0, 0, 0, 0],
    outline:
      layer === "halo"
        ? { color: [255, 255, 255, 0.9 * fade], width: 5 - 2 * t }
        : { color: [22, 24, 29, 0.85 * fade], width: 2 - t },
  };
}

/**
 * Rings that spread from each place's centre and fade, about two seconds in
 * all. They run in the view's own graphics, so clearing the outline clears
 * them too; `alive` stops them early when a newer request has taken over.
 */
function ripple(view: MapView, geometries: Geometry[], alive: () => boolean) {
  const centres = geometries.flatMap((geometry) => {
    const centre = (geometry as Polygon).centroid ?? geometry.extent?.center;
    return centre ? [centre] : [];
  });
  const rings = centres.flatMap((centre) =>
    Array.from({ length: RIPPLE.rings }, (_, index) =>
      (["halo", "core"] as const).map((layer) => ({
        delay: index * RIPPLE.gapMs,
        layer,
        graphic: new Graphic({
          geometry: centre,
          symbol: ringSymbol(0, layer) as never,
          visible: false,
        }),
      })),
    ).flat(),
  );
  view.graphics.addMany(rings.map((ring) => ring.graphic));
  const start = performance.now();
  const frame = (now: number) => {
    let running = false;
    for (const ring of rings) {
      const t = (now - start - ring.delay) / RIPPLE.durationMs;
      ring.graphic.visible = t >= 0 && t < 1;
      if (t < 1) running = true;
      if (ring.graphic.visible) ring.graphic.symbol = ringSymbol(t, ring.layer) as never;
    }
    if (running && alive()) requestAnimationFrame(frame);
    else view.graphics.removeMany(rings.map((ring) => ring.graphic));
  };
  requestAnimationFrame(frame);
}

const MAINE_EXTENT = {
  xmin: -71.5,
  ymin: 42.9,
  xmax: -66.8,
  ymax: 47.5,
  spatialReference: { wkid: 4326 },
};

interface Props {
  spec: MapSpec | null;
  note: SurveyNote | null;
  onMunicipalitiesLoaded?: (municipalities: Municipality[]) => void;
  /** Called with the town or county clicked, whichever unit is showing. */
  onSelect?: (place: SelectedPlace) => void;
  /** Reports the unit the reader switched to, so a caller can follow it. */
  onLevelChange?: (level: SelectedPlace["level"]) => void;
  /** Shows the town search box, which zooms to a town and selects it. */
  searchable?: boolean;
  /** Drawn under the town search, in the same column: the News map's dates. */
  belowSearch?: ReactNode;
  /**
   * GEOIDs an Ask answer, or one of its place chips, is about: the map flies
   * to them and outlines them. No GEOIDs is a statewide answer, which puts
   * back the whole state if an earlier answer had zoomed in. `at` tells two
   * identical requests apart, so a chip clicked again flies again. Null
   * leaves the view alone (News map).
   */
  focus?: { geoids: string[]; at: number } | null;
}

export function MapPanel({
  spec,
  note,
  onMunicipalitiesLoaded,
  onSelect,
  onLevelChange,
  searchable = false,
  belowSearch = null,
  focus = null,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const townLayerRef = useRef<GeoJSONLayer | null>(null);
  const countyLayerRef = useRef<GeoJSONLayer | null>(null);
  const countyLinesRef = useRef<GeoJSONLayer | null>(null);
  const unorganizedRef = useRef<GeoJSONLayer | null>(null);
  const viewRef = useRef<MapView | null>(null);
  const [municipalities, setMunicipalities] = useState<Municipality[]>([]);
  const [layers, setLayers] = useState<LayerState>(DEFAULT_LAYER_STATE);
  const [countiesAvailable, setCountiesAvailable] = useState(false);
  const [countyNames, setCountyNames] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  // The place under the pointer, named the way the panel names it, with a
  // town's county under its name.
  const [hover, setHover] = useState<{
    name: string;
    county?: string;
    x: number;
    y: number;
  } | null>(null);
  // Read inside the view's click handler, which is registered once.
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const searchableRef = useRef(searchable);
  searchableRef.current = searchable;
  // Bumped by every outline request, so a slow query cannot draw a stale one.
  const outlineRequestRef = useRef(0);
  // Whether an Ask answer zoomed in, so a statewide one knows to zoom back out.
  const zoomedForAnswerRef = useRef(false);

  // Build the view once. The empty dependency list is load-bearing: recreating
  // a MapView on re-render leaks WebGL contexts and loses the user's position.
  useEffect(() => {
    if (!containerRef.current) return;
    let view: MapView | undefined;
    let blobUrl: string | undefined;
    let countyBlobUrl: string | undefined;
    let cancelled = false;

    async function build() {
      try {
        const [boundaries, muniResponse, countyBoundaries, countyResponse] = await Promise.all([
          fetch(boundariesUrl("town")).then((r) => {
            if (!r.ok) throw new Error("No boundary set has been ingested yet.");
            return r.json();
          }),
          fetchMunicipalities(),
          fetch(boundariesUrl("county")).then((r) => (r.ok ? r.json() : null)),
          fetchCounties().catch(() => ({ counties: [] as County[] })),
        ]);
        if (cancelled) return;

        const byGeoid = new Map(muniResponse.municipalities.map((m) => [m.geoid, m]));
        const townNames = displayNames(muniResponse.municipalities);
        const merged = {
          ...boundaries,
          features: boundaries.features.map(
            (feature: { properties: { geoid: string } }, index: number) => {
              const municipality = byGeoid.get(feature.properties.geoid);
              return {
                ...feature,
                properties: {
                  OBJECTID: index + 1,
                  geoid: feature.properties.geoid,
                  name: townNames[feature.properties.geoid] ?? feature.properties.geoid,
                  muni_type: municipality?.muni_type ?? "other",
                },
              };
            },
          ),
        };

        blobUrl = URL.createObjectURL(
          new Blob([JSON.stringify(merged)], { type: "application/geo+json" }),
        );

        // Counties are a second static layer, loaded once alongside the towns.
        // Both stay mounted and visibility is toggled, so switching level is
        // instant and neither is ever refetched.
        const countyByGeoid = new Map(countyResponse.counties.map((c) => [c.geoid, c]));
        const mergedCounties = countyBoundaries && {
          ...countyBoundaries,
          features: countyBoundaries.features.map(
            (feature: { properties: { geoid: string } }, index: number) => ({
              ...feature,
              properties: {
                OBJECTID: index + 1,
                geoid: feature.properties.geoid,
                name: countyByGeoid.get(feature.properties.geoid)?.name ?? "County",
                muni_type: "county",
              },
            }),
          ),
        };
        if (mergedCounties) {
          countyBlobUrl = URL.createObjectURL(
            new Blob([JSON.stringify(mergedCounties)], { type: "application/geo+json" }),
          );
        }

        const layer = new GeoJSONLayer({
          url: blobUrl,
          objectIdField: "OBJECTID",
          // Without this a click returns only the fields the renderer needs,
          // the GEOID, and the panel has no name to show.
          outFields: ["geoid", "name", "muni_type"],
          title: "Maine municipalities",
          renderer: {
            type: "simple",
            symbol: symbolFor("not_surveyed"),
          } as never,
          // No map popup: it listed the Census GEOID. The hover label names the
          // place, and a click opens it in the side panel.
          popupEnabled: false,
        });

        townLayerRef.current = layer;

        const countyLayer = countyBlobUrl
          ? new GeoJSONLayer({
              url: countyBlobUrl,
              objectIdField: "OBJECTID",
              outFields: ["geoid", "name"],
              title: "Maine counties",
              visible: false,
              renderer: { type: "simple", symbol: symbolFor("not_surveyed") } as never,
              popupEnabled: false,
            })
          : null;
        countyLayerRef.current = countyLayer;
        setCountiesAvailable(Boolean(countyLayer));

        // County outlines drawn over the town view. A hollow fill, so the
        // coverage colours beneath stay readable while the reader can still
        // tell which county a town sits in.
        const countyLines = countyBlobUrl
          ? new GeoJSONLayer({
              url: countyBlobUrl,
              objectIdField: "OBJECTID",
              title: "County lines",
              visible: false,
              popupEnabled: false,
              renderer: {
                type: "simple",
                symbol: {
                  type: "simple-fill",
                  color: [0, 0, 0, 0],
                  outline: { color: "#333333", width: 1.6 },
                },
              } as never,
            })
          : null;
        countyLinesRef.current = countyLines;

        // The 42 subdivisions with no town government. Substantive rather than
        // decorative: they have no selectboard to report on, so their apparent
        // coverage gap is a fact about Maine's organisation, not journalism.
        const unorganized = new GeoJSONLayer({
          url: blobUrl,
          objectIdField: "OBJECTID",
          title: "Unorganized territory",
          visible: false,
          popupEnabled: false,
          definitionExpression: "muni_type = 'unorganized' OR muni_type = 'gore'",
          renderer: {
            type: "simple",
            symbol: {
              type: "simple-fill",
              color: [0, 0, 0, 0],
              outline: { color: COLOURS.ungovernedOutline, width: 1.4, style: "dash" },
            },
          } as never,
        });
        unorganizedRef.current = unorganized;

        const initialBasemap = basemapById(DEFAULT_LAYER_STATE.basemap);
        view = new MapView({
          container: containerRef.current!,
          map: new ArcGISMap({
            basemap: buildBasemap(initialBasemap),
            layers: [
              layer,
              ...(countyLayer ? [countyLayer] : []),
              ...(countyLines ? [countyLines] : []),
              unorganized,
            ],
          }),
          extent: MAINE_EXTENT,
          constraints: { snapToZoom: false },
        });
        viewRef.current = view;

        // One handler for both units: hit-test whichever data layer is visible.
        view.on("click", async (event) => {
          // On the News map a click moves on from a searched town, so its
          // outline goes. In Ask the outline belongs to the answer and stays.
          if (searchableRef.current) clearOutline();
          const target = layer.visible ? layer : countyLayer;
          if (!view || !target || !onSelectRef.current) return;
          const hit = await view.hitTest(event, { include: [target] });
          const graphic = hit.results.find((result) => result.type === "graphic");
          const attributes = graphic && "graphic" in graphic ? graphic.graphic.attributes : null;
          if (attributes?.geoid) {
            const geoid = String(attributes.geoid);
            const level = target === layer ? "town" : "county";
            // The name comes from the attribute rows loaded with the map, so
            // a click always shows "Brewer city", never a bare GEOID.
            const known = level === "town" ? townNames[geoid] : countyByGeoid.get(geoid)?.name;
            onSelectRef.current({
              geoid,
              name: known ?? (attributes.name ? String(attributes.name) : geoid),
              level,
            });
          }
        });

        // Hovering names the place under the pointer: a town in the town view,
        // a county in the county view. One hit test in flight at a time, so a
        // fast-moving mouse does not queue hundreds of them.
        let hovering = false;
        view.on("pointer-move", (event) => {
          if (hovering || !view) return;
          const target = layer.visible ? layer : countyLayer;
          if (!target) return;
          hovering = true;
          const { x, y } = event;
          view
            .hitTest(event, { include: [target] })
            .then((hit) => {
              const graphic = hit.results.find((result) => result.type === "graphic");
              const attributes =
                graphic && "graphic" in graphic ? graphic.graphic.attributes : null;
              const geoid = attributes?.geoid ? String(attributes.geoid) : null;
              const name = geoid
                ? target === layer
                  ? townNames[geoid]
                  : countyByGeoid.get(geoid)?.name
                : undefined;
              // A town's GEOID starts with its county's, so the county
              // needs no lookup table of its own.
              const county =
                geoid && target === layer
                  ? countyByGeoid.get(geoid.slice(0, 5))?.full_name
                  : undefined;
              setHover(name ? { name, county, x, y } : null);
              if (containerRef.current) containerRef.current.style.cursor = name ? "pointer" : "";
            })
            .catch(() => undefined)
            .finally(() => {
              hovering = false;
            });
        });
        view.on("pointer-leave", () => setHover(null));

        setCountyNames(Object.fromEntries(countyResponse.counties.map((c) => [c.geoid, c.name])));
        setMunicipalities(muniResponse.municipalities);
        onMunicipalitiesLoaded?.(muniResponse.municipalities);
      } catch (exc) {
        if (!cancelled) setError(exc instanceof Error ? exc.message : String(exc));
      }
    }

    void build();

    return () => {
      cancelled = true;
      view?.destroy();
      if (blobUrl) URL.revokeObjectURL(blobUrl);
      if (countyBlobUrl) URL.revokeObjectURL(countyBlobUrl);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Every answer is a renderer swap. No features change, no data is refetched.
  // Both levels are recomputed so switching between them is also instant.
  useEffect(() => {
    if (municipalities.length === 0 || !spec || !note) return;
    if (townLayerRef.current) {
      townLayerRef.current.renderer = rendererFor(spec, municipalities, note) as never;
    }
    if (countyLayerRef.current) {
      countyLayerRef.current.renderer = countyRendererFor(spec, municipalities, note) as never;
    }
  }, [spec, note, municipalities]);

  // Every control below changes how existing layers draw. None fetches.
  useEffect(() => {
    const town = townLayerRef.current;
    const county = countyLayerRef.current;
    if (town) {
      town.visible = layers.level === "town";
      town.opacity = layers.opacity;
    }
    if (county) {
      county.visible = layers.level === "county";
      county.opacity = layers.opacity;
    }
    if (countyLinesRef.current) {
      // Redundant while the county view is showing its own boundaries.
      countyLinesRef.current.visible = layers.showCountyLines && layers.level === "town";
    }
    if (unorganizedRef.current) {
      unorganizedRef.current.visible = layers.showUnorganized;
    }
  }, [layers]);

  useEffect(() => {
    onLevelChange?.(layers.level);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layers.level]);

  // Swapping the background replaces the basemap's tile layer in place, so the
  // data layers and the view position are untouched.
  useEffect(() => {
    const view = viewRef.current;
    if (!view?.map) return;
    view.map.basemap = buildBasemap(basemapById(layers.basemap));
  }, [layers.basemap]);

  const searchOptions = useMemo(
    () => townOptions(municipalities, countyNames),
    [municipalities, countyNames],
  );

  function clearOutline() {
    outlineRequestRef.current += 1;
    viewRef.current?.graphics.removeAll();
  }

  /**
   * Outline towns (10-digit GEOIDs) and counties (5-digit) and zoom to them,
   * with some room around so the neighbours say where they are.
   */
  async function showPlaces(geoids: string[]) {
    const view = viewRef.current;
    if (!view) return;
    const request = ++outlineRequestRef.current;
    const inList = (ids: string[]) => ids.map((id) => `'${id}'`).join(", ");
    const towns = geoids.filter((id) => /^\d{10}$/.test(id));
    const counties = geoids.filter((id) => /^\d{5}$/.test(id));
    const queries = [
      towns.length > 0 ? { layer: townLayerRef.current, ids: towns } : null,
      counties.length > 0 ? { layer: countyLayerRef.current, ids: counties } : null,
    ].flatMap((query) =>
      query?.layer
        ? [
            query.layer.queryFeatures({
              where: `geoid IN (${inList(query.ids)})`,
              returnGeometry: true,
              outSpatialReference: view.spatialReference,
            }),
          ]
        : [],
    );
    const results = await Promise.all(queries).catch(() => []);
    if (request !== outlineRequestRef.current) return;
    const geometries = results.flatMap((result) =>
      result.features.flatMap((feature) => (feature.geometry ? [feature.geometry] : [])),
    );
    const extents = geometries.flatMap((geometry) => (geometry.extent ? [geometry.extent] : []));
    if (extents.length === 0) return;

    view.graphics.removeAll();
    for (const geometry of geometries) {
      for (const outline of FOUND_OUTLINES) {
        view.graphics.add(
          new Graphic({
            geometry,
            symbol: { type: "simple-fill", color: [0, 0, 0, 0], outline } as never,
          }),
        );
      }
    }
    const extent = extents.reduce((all: Extent, next) => all.union(next), extents[0].clone());
    // A lone town gets three times its size; a county, or several places, is
    // already big enough to show where it sits.
    const room = towns.length === 1 && counties.length === 0 ? 3 : 1.6;
    const arrived = await view
      .goTo(extent.expand(room), { duration: 900 })
      .then(() => true)
      .catch(() => false);
    // A ripple once the map lands, so the eye finds the place. Skipped when the
    // flight was interrupted, and for readers who ask for less motion.
    if (arrived && request === outlineRequestRef.current && !prefersLessMotion()) {
      ripple(view, geometries.slice(0, 5), () => request === outlineRequestRef.current);
    }
  }

  // Switching between the News map and Ask takes the other mode's outline away.
  useEffect(() => {
    clearOutline();
  }, [searchable]);

  // Each Ask answer: zoom to the places it is about, or back to the whole
  // state after one that was about a place. Waits for the map to be built.
  const focusKey = focus === null ? null : `${focus.geoids.join(",")}|${focus.at}`;
  useEffect(() => {
    const view = viewRef.current;
    if (focus === null || !view || municipalities.length === 0) return;
    if (focus.geoids.length === 0) {
      if (!zoomedForAnswerRef.current) return;
      zoomedForAnswerRef.current = false;
      clearOutline();
      // A real Extent: goTo does not autocast a plain object the way the
      // MapView constructor does, and would quietly stay put.
      void view.goTo(new Extent(MAINE_EXTENT), { duration: 900 }).catch(() => undefined);
      return;
    }
    zoomedForAnswerRef.current = true;
    void showPlaces(focus.geoids);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusKey, municipalities]);

  /** Zoom to a searched town, outline it, and open it as a click would. */
  function findTown(option: TownOption) {
    // A town cannot be seen in the county view, so the map shows towns.
    if (layers.level !== "town") setLayers((state) => ({ ...state, level: "town" }));
    onSelectRef.current?.({ geoid: option.geoid, name: option.name, level: "town" });
    void showPlaces([option.geoid]);
  }

  const legend = spec
    ? legendFor(spec, layers.level)
    : legendFor({ kind: "none" } as MapSpec, layers.level);

  return (
    <div className="map-panel">
      <div ref={containerRef} className="map-view" />

      {searchable && (searchOptions.length > 0 || belowSearch) && (
        <div className="map-search-stack">
          {searchOptions.length > 0 && (
            <TownSearch options={searchOptions} onPick={findTown} onClear={clearOutline} />
          )}
          {belowSearch}
        </div>
      )}

      {hover && (
        <div className="map-hover" style={{ left: hover.x + 14, top: hover.y + 14 }}>
          {hover.name}
          {hover.county && <small>{hover.county}</small>}
        </div>
      )}

      {error && (
        <div className="map-overlay map-error">
          <strong>The map could not load.</strong>
          <p>{error}</p>
        </div>
      )}

      {/* A spec that cannot draw says why, rather than leaving a blank panel
          the reader has to interpret. */}
      {spec?.status === "unavailable" && spec.reason && (
        <div className="map-overlay map-note">{spec.reason}</div>
      )}

      <LayersPanel state={layers} onChange={setLayers} countiesAvailable={countiesAvailable} />

      <div className="legend">
        {legend.map((entry) => (
          <div key={entry.label} className="legend-row">
            <span
              className={`swatch${entry.hatched ? " swatch-hatched" : ""}`}
              style={{ background: entry.swatch }}
            />
            {entry.label}
          </div>
        ))}
      </div>
    </div>
  );
}
