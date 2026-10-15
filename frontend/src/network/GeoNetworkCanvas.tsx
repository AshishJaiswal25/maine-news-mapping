/**
 * The coverage network drawn on Maine.
 *
 * The same nodes, links, filters and look as the graph view, placed where they
 * are: each town at its interior point over the town boundaries, each outlet at
 * its home town. A link runs from a newsroom to the place a story was about, so
 * the map shows how far each outlet's coverage reaches. Hovering a node or a
 * town focuses its connections the way the graph does and shows a card with
 * its counts; clicking opens the same drawer, with the place's stories.
 *
 * Drawn with ECharts' geo coordinate system, so it shares the graph view's
 * series options rather than reimplementing hover, focus and selection.
 */

import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts/core";
import { GraphChart } from "echarts/charts";
import { GeoComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

import type { BuiltGraph, GraphNode, NetworkControls } from "./graph";
import type { LonLat } from "./geoLayout";

echarts.use([GraphChart, GeoComponent, TooltipComponent, CanvasRenderer]);

const MAP_NAME = "maine-towns";
const TEXT = { primary: "#ffffff", secondary: "#c3c2b7", muted: "#8f8e88" };

interface Props {
  graph: BuiltGraph;
  look: NetworkControls["look"];
  /** The town boundary FeatureCollection, each feature carrying a geoid. */
  boundaries: unknown;
  positions: Map<string, LonLat>;
  /** GEOID to the name a reader sees, for towns the filters leave out. */
  names: Record<string, string>;
  selectedId: string | null;
  visible: boolean;
  onSelect: (id: string | null) => void;
}

const escape = (text: string) =>
  text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const shortDomain = (domain: string) => domain.replace(/\.(com|net|org|tv|biz|me)$/, "");

type Neighbour = { node: GraphNode; value: number };

function card(node: GraphNode, related: Neighbour[]): string {
  const line = (label: string, value: string | number) =>
    `<div class="nt-row"><span>${label}</span><strong>${value}</strong></div>`;
  const top = (heading: string) =>
    related.length === 0
      ? ""
      : `<div class="nt-list"><div class="nt-list-head">${heading}</div>` +
        related
          .slice(0, 4)
          .map(
            ({ node: other, value }) =>
              `<div class="nt-row"><span>${escape(
                other.kind === "outlet" ? shortDomain(other.name) : other.name,
              )}</span><strong>${value}</strong></div>`,
          )
          .join("") +
        (related.length > 4 ? `<div class="nt-more">and ${related.length - 4} more</div>` : "") +
        `</div>`;

  if (node.kind === "outlet" && node.outlet) {
    const o = node.outlet;
    return (
      `<div class="nt-title">${escape(o.domain)}</div>` +
      line("Based in", o.home_town ? escape(o.home_town) : "no fixed home") +
      line("Reach", o.reach === "statewide" ? "Statewide" : "Local") +
      line("Stories in view", node.value) +
      line("Places covered", related.length) +
      top("Most covered") +
      `<div class="nt-note">Click for its details</div>`
    );
  }
  if (node.kind === "desert") {
    return (
      `<div class="nt-title">${escape(node.name)}</div>` +
      `<div class="nt-sub">${escape(node.county)}</div>` +
      `<div class="nt-note">No tagged story in the indexed outlets in this window</div>`
    );
  }
  return (
    `<div class="nt-title">${escape(node.name)}</div>` +
    `<div class="nt-sub">${escape(node.county)}</div>` +
    line("Stories in view", node.value) +
    line("Outlets", related.length) +
    top("Covered by") +
    `<div class="nt-note">Click for the stories</div>`
  );
}

function mapSize(node: GraphNode): number {
  const v = Math.max(0, node.value);
  if (node.kind === "outlet") return Math.min(26, 8 + 1.7 * Math.sqrt(v));
  if (node.kind === "desert") return 3;
  if (node.kind === "county") return Math.min(18, 5 + 1.3 * Math.sqrt(v));
  return Math.min(20, 3 + 1.5 * Math.sqrt(v));
}

export function GeoNetworkCanvas({
  graph,
  look,
  boundaries,
  positions,
  names,
  selectedId,
  visible,
  onSelect,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const indexRef = useRef(new Map<string, number>());
  const nodeIdsRef = useRef(new Set<string>());

  const placed = useMemo(
    () => graph.nodes.filter((node) => positions.has(node.id)),
    [graph.nodes, positions],
  );

  // Every node's neighbours, heaviest first, for the hover cards.
  const related = useMemo(() => {
    const byId = new Map(graph.nodes.map((n) => [n.id, n]));
    const out = new Map<string, Neighbour[]>();
    const add = (from: string, to: string, value: number) => {
      const node = byId.get(to);
      if (node) out.set(from, [...(out.get(from) ?? []), { node, value }]);
    };
    for (const link of graph.links) {
      add(link.source, link.target, link.value);
      add(link.target, link.source, link.value);
    }
    for (const list of out.values()) list.sort((a, b) => b.value - a.value);
    return out;
  }, [graph]);

  useEffect(() => {
    if (!containerRef.current) return;
    echarts.registerMap(MAP_NAME, boundaries as never);
    const chart = echarts.init(containerRef.current, undefined, { renderer: "canvas" });
    chartRef.current = chart;
    chart.on("click", (params) => {
      if (params.componentType === "geo") {
        // A click on a town's area selects that town, when the filters show it.
        const id = `p:${params.name}`;
        onSelectRef.current(nodeIdsRef.current.has(id) ? id : null);
      } else if (params.dataType === "node") {
        onSelectRef.current(String((params.data as { id: string }).id));
      }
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
    indexRef.current = new Map(placed.map((node, index) => [node.id, index]));
    nodeIdsRef.current = new Set(placed.map((node) => node.id));
    const byGeoid = new Map(
      placed.filter((n) => n.place).map((n) => [n.place!.geoid, n] as [string, GraphNode]),
    );
    // "Auto" labels what a map can carry without labels piling up: the
    // busiest outlet in each home town, and the most-covered places. Every
    // other name appears on hover.
    const labelled = new Set<string>();
    const busiestAtHome = new Map<string, GraphNode>();
    for (const node of placed) {
      if (node.kind !== "outlet") continue;
      const home = node.outlet?.home_geoid ?? node.id;
      const current = busiestAtHome.get(home);
      if (!current || node.value > current.value) busiestAtHome.set(home, node);
    }
    for (const node of busiestAtHome.values()) labelled.add(node.id);
    placed
      .filter((node) => node.kind === "town" || node.kind === "county")
      .sort((a, b) => b.value - a.value)
      .slice(0, 10)
      .forEach((node) => labelled.add(node.id));
    const showLabel = (node: GraphNode) =>
      look.labels === "all"
        ? node.kind !== "desert"
        : look.labels === "auto"
          ? labelled.has(node.id)
          : false;

    chart.setOption(
      {
        backgroundColor: "transparent",
        tooltip: {
          trigger: "item",
          confine: true,
          enterable: false,
          backgroundColor: "rgba(30, 30, 28, 0.96)",
          borderColor: "#3a3a37",
          borderWidth: 1,
          padding: [10, 12],
          extraCssText: "border-radius:10px; box-shadow:0 8px 24px rgba(0,0,0,.45); min-width:180px;",
          textStyle: { color: TEXT.primary, fontSize: 12 },
          formatter: (params: {
            componentType: string;
            dataType?: string;
            name: string;
            data?: { node?: GraphNode; value?: number };
          }) => {
            if (params.componentType === "geo") {
              const node = byGeoid.get(params.name);
              if (node) return card(node, related.get(node.id) ?? []);
              const name = names[params.name] ?? params.name;
              return (
                `<div class="nt-title">${escape(name)}</div>` +
                `<div class="nt-note">Not in the current filters</div>`
              );
            }
            if (params.dataType === "edge") {
              const n = Number(params.data?.value ?? 0);
              return `<strong>${n}</strong> ${n === 1 ? "story" : "stories"}`;
            }
            const node = params.data?.node;
            return node ? card(node, related.get(node.id) ?? []) : "";
          },
        },
        geo: {
          map: MAP_NAME,
          nameProperty: "geoid",
          roam: true,
          scaleLimit: { min: 0.8, max: 14 },
          // A degree of longitude is about 71% of a degree of latitude here.
          aspectScale: 0.72,
          layoutCenter: ["50%", "50%"],
          layoutSize: "96%",
          itemStyle: { areaColor: "#22221f", borderColor: "#3b3b37", borderWidth: 0.4 },
          emphasis: {
            itemStyle: { areaColor: "#2b3c55", borderColor: "#6da7ec", borderWidth: 0.8 },
            label: { show: false },
          },
          select: { disabled: true },
          tooltip: { show: true },
        },
        series: [
          {
            type: "graph",
            coordinateSystem: "geo",
            geoIndex: 0,
            cursor: "pointer",
            selectedMode: "single",
            select: {
              itemStyle: { borderColor: "#ffffff", borderWidth: 2.5 },
              label: { show: true, color: TEXT.primary },
            },
            data: placed.map((node) => {
              const [lon, lat] = positions.get(node.id)!;
              const size = mapSize(node);
              return {
                id: node.id,
                name: node.name,
                value: [lon, lat, node.value],
                node,
                symbol: node.kind === "county" ? "diamond" : "circle",
                symbolSize: size,
                itemStyle: {
                  color: node.colour,
                  borderColor: "rgba(0,0,0,0.45)",
                  borderWidth: 0.6,
                  shadowBlur: look.glow && node.kind !== "desert" ? Math.min(22, size * 1.1) : 0,
                  shadowColor: node.colour,
                  opacity: node.kind === "desert" ? 0.6 : 1,
                },
                label: {
                  show: showLabel(node),
                  color: node.kind === "outlet" ? TEXT.primary : TEXT.secondary,
                  fontSize: node.kind === "outlet" ? 11.5 : 10.5,
                  fontWeight: node.kind === "outlet" ? 600 : 400,
                  position: node.kind === "outlet" ? "top" : "right",
                  distance: 4,
                  formatter: node.kind === "outlet" ? shortDomain(node.name) : undefined,
                  textBorderColor: "#1a1a19",
                  textBorderWidth: 3,
                },
              };
            }),
            links: graph.links
              .filter((link) => positions.has(link.source) && positions.has(link.target))
              .map((link) => ({
                source: link.source,
                target: link.target,
                value: link.value,
                lineStyle: { width: Math.min(5, 0.5 + Math.log2(1 + link.value) * 0.8) },
              })),
            lineStyle: { color: "source", opacity: 0.16, curveness: 0.2 },
            emphasis: {
              focus: "adjacency",
              scale: 1.2,
              label: { show: true, color: TEXT.primary },
              lineStyle: { opacity: 0.9, width: 2.2 },
            },
            blur: {
              itemStyle: { opacity: 0.12 },
              lineStyle: { opacity: 0.03 },
              label: { show: false },
            },
            labelLayout: { hideOverlap: true },
          },
        ],
      } as never,
      { notMerge: false, replaceMerge: ["series"] },
    );
  }, [placed, graph.links, positions, look, related, names, boundaries]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.dispatchAction({
      type: "unselect",
      seriesIndex: 0,
      dataIndex: [...indexRef.current.values()],
    });
    chart.dispatchAction({ type: "downplay", seriesIndex: 0 });
    const index = selectedId ? indexRef.current.get(selectedId) : undefined;
    if (index !== undefined) {
      chart.dispatchAction({ type: "select", seriesIndex: 0, dataIndex: index });
      chart.dispatchAction({ type: "highlight", seriesIndex: 0, dataIndex: index });
      chart.dispatchAction({ type: "showTip", seriesIndex: 0, dataIndex: index });
    }
  }, [selectedId, placed, look]);

  useEffect(() => {
    if (visible) chartRef.current?.resize();
  }, [visible]);

  return <div ref={containerRef} className="network-canvas" />;
}
