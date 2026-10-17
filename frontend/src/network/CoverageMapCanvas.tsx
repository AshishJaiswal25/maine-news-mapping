/**
 * The coverage network as a town map.
 *
 * No nodes or lines: each town is shaded by its stories under the filters on
 * the left, the same filters and the same counts as the graph view, so a town
 * that glows in the graph is bright here too. Hovering a town shows a card
 * with its count and the outlets that cover it; clicking opens the drawer
 * with its stories.
 *
 * Counts are distinct stories, as in the graph: a story three outlets ran
 * counts once at the place it is about.
 *
 * A town picked in the search is zoomed to and outlined, whether or not it
 * has a story under the filters.
 */

import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts/core";
import { GeoComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

import { type BuiltGraph, type GraphNode, NODE_COLOURS, quantileBreaks, rampFor } from "./graph";
import { type MapFocus, MAX_ZOOM, focusView } from "./mapFocus";

export type { MapFocus };

echarts.use([GeoComponent, TooltipComponent, CanvasRenderer]);

const MAP_NAME = "maine-towns";

/** Fills for towns with nothing to shade. */
export const MAP_FILLS = {
  /** In the filters, but no story under them. */
  none: "#e6e9ed",
  /** Left out by a place or county filter. */
  filtered: "#f8f9fa",
  border: "#ffffff",
} as const;

interface Props {
  graph: BuiltGraph;
  /** The town boundary FeatureCollection, each feature carrying a geoid. */
  boundaries: unknown;
  /** GEOID to the name a reader sees. */
  names: Record<string, string>;
  /** Town GEOIDs the place and county filters keep. */
  allowedTowns: Set<string>;
  selectedId: string | null;
  /** A town picked in the search, to zoom to and outline. */
  focus: MapFocus | null;
  visible: boolean;
  onSelect: (id: string | null) => void;
}

const escape = (text: string) =>
  text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const shortDomain = (domain: string) => domain.replace(/\.(com|net|org|tv|biz|me)$/, "");

type Coverer = { node: GraphNode; value: number };


/** The hover card, in the News map's white and blue. */
function card(name: string, node: GraphNode | undefined, coverers: Coverer[], allowed: boolean) {
  const row = (label: string, value: string | number) =>
    `<div class="mt-row"><span>${label}</span><strong>${value}</strong></div>`;
  if (!node || node.value === 0) {
    return (
      `<div class="mt-title">${escape(name)}</div>` +
      (node ? `<div class="mt-sub">${escape(node.county)}</div>` : "") +
      `<div class="mt-note">${
        allowed ? "No story under these filters" : "Left out by the filters on the left"
      }</div>`
    );
  }
  const list =
    coverers.length === 0
      ? ""
      : `<div class="mt-list"><div class="mt-list-head">Covered by</div>` +
        coverers
          .slice(0, 5)
          .map(({ node: outlet, value }) => row(escape(shortDomain(outlet.name)), value))
          .join("") +
        (coverers.length > 5 ? `<div class="mt-more">and ${coverers.length - 5} more</div>` : "") +
        `</div>`;
  return (
    `<div class="mt-title">${escape(name)}</div>` +
    `<div class="mt-sub">${escape(node.county)}</div>` +
    row("Stories", node.value) +
    row("Outlets", coverers.length) +
    list +
    `<div class="mt-note">Click for the stories</div>`
  );
}

export function CoverageMapCanvas({
  graph,
  boundaries,
  names,
  allowedTowns,
  selectedId,
  focus,
  visible,
  onSelect,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const townIdsRef = useRef(new Set<string>());

  // Town nodes by GEOID, and who covers each, heaviest first.
  const { towns, coverers, breaks } = useMemo(() => {
    const towns = new Map<string, GraphNode>();
    for (const node of graph.nodes) {
      if ((node.kind === "town" || node.kind === "desert") && node.place) {
        towns.set(node.place.geoid, node);
      }
    }
    const byId = new Map(graph.nodes.map((n) => [n.id, n]));
    const coverers = new Map<string, Coverer[]>();
    for (const link of graph.links) {
      const outlet = byId.get(link.source);
      if (!outlet) continue;
      coverers.set(link.target, [...(coverers.get(link.target) ?? []), { node: outlet, value: link.value }]);
    }
    for (const list of coverers.values()) list.sort((a, b) => b.value - a.value);
    const breaks = quantileBreaks([...towns.values()].map((n) => n.value));
    return { towns, coverers, breaks };
  }, [graph]);

  useEffect(() => {
    if (!containerRef.current) return;
    echarts.registerMap(MAP_NAME, boundaries as never);
    const chart = echarts.init(containerRef.current, undefined, { renderer: "canvas" });
    chartRef.current = chart;
    chart.on("click", (params) => {
      if (params.componentType !== "geo") return;
      const id = `p:${params.name}`;
      onSelectRef.current(townIdsRef.current.has(id) ? id : null);
    });
    chart.getZr().on("click", (event) => {
      if (!event.target) onSelectRef.current(null);
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(containerRef.current);
    return () => {
      observer.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, [boundaries]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    townIdsRef.current = new Set(
      [...towns.values()].filter((n) => n.value > 0).map((n) => n.id),
    );
    const selectedGeoid = selectedId?.startsWith("p:") ? selectedId.slice(2) : null;
    // A searched town is outlined even when it has no story to open.
    const outlined = selectedGeoid ?? focus?.geoid ?? null;

    const regions = Object.keys(names).map((geoid) => {
      const node = towns.get(geoid);
      const fill = node
        ? node.value > 0
          ? rampFor(node.value, breaks)
          : NODE_COLOURS.desert
        : allowedTowns.has(geoid)
          ? MAP_FILLS.none
          : MAP_FILLS.filtered;
      const selected = geoid === outlined;
      return {
        name: geoid,
        itemStyle: {
          areaColor: fill,
          borderColor: selected ? "#16181d" : MAP_FILLS.border,
          borderWidth: selected ? 1.8 : 0.4,
        },
        // Hover keeps the town's own shade and outlines it, rather than
        // ECharts' default yellow, which would read as a value.
        emphasis: { itemStyle: { areaColor: fill } },
      };
    });

    chart.setOption(
      {
        backgroundColor: "transparent",
        tooltip: {
          trigger: "item",
          confine: true,
          backgroundColor: "#ffffff",
          borderColor: "#6da7ec",
          borderWidth: 1,
          padding: [8, 11],
          extraCssText:
            "border-radius:8px; box-shadow:0 4px 14px rgba(28,92,171,.25); min-width:170px;",
          textStyle: { color: "#1c5cab", fontSize: 12 },
        },
        geo: {
          map: MAP_NAME,
          nameProperty: "geoid",
          roam: true,
          scaleLimit: { min: 0.8, max: MAX_ZOOM },
          // A degree of longitude is about 71% of a degree of latitude here.
          aspectScale: 0.72,
          layoutCenter: ["50%", "50%"],
          layoutSize: "96%",
          itemStyle: { areaColor: MAP_FILLS.none, borderColor: MAP_FILLS.border, borderWidth: 0.4 },
          emphasis: {
            itemStyle: { borderColor: "#1c5cab", borderWidth: 1.4 },
            label: { show: false },
          },
          select: { disabled: true },
          // The formatter has to sit on the geo component itself: ECharts does
          // not pass a geo region to the global tooltip formatter, and falls
          // back to printing the region's id, the bare GEOID.
          tooltip: {
            show: true,
            formatter: (params: { name: string }) => {
              const node = towns.get(params.name);
              return card(
                names[params.name] ?? params.name,
                node,
                node ? (coverers.get(node.id) ?? []) : [],
                allowedTowns.has(params.name),
              );
            },
          },
          regions,
        },
      } as never,
      { notMerge: false },
    );
  }, [towns, coverers, breaks, names, allowedTowns, selectedId, focus, boundaries]);

  // Zoom to a searched town. Set apart from the option above, which leaves
  // the reader's own pan and zoom alone when the filters change.
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !focus) return;
    const target = focusView(boundaries, focus.geoid);
    if (target) chart.setOption({ geo: target } as never);
  }, [focus, boundaries]);

  useEffect(() => {
    if (visible) chartRef.current?.resize();
  }, [visible]);

  return <div ref={containerRef} className="network-canvas" />;
}
