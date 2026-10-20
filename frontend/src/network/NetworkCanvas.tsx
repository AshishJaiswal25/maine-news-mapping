/**
 * The force-directed canvas, drawn with ECharts.
 *
 * Styled after Obsidian's graph view: a dark canvas, nodes that glow in their
 * own colour, faint curved links, and hover-to-focus - hovering a node fades
 * everything that is not its neighbour, so "which towns does this outlet
 * reach" is answered by pointing at it. Dots then travel along the lit links,
 * outlet to town, the way the stories went (storyFlow.ts).
 *
 * Imported piecemeal from echarts/core so only the graph chart, tooltip and
 * canvas renderer ship, not the whole library.
 */

import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { GraphChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

import type { BuiltGraph, GraphNode, NetworkControls } from "./graph";
import { type StoryFlow, linksFor, storyFlow } from "./storyFlow";

echarts.use([GraphChart, TooltipComponent, CanvasRenderer]);

const TEXT = { primary: "#16181d", secondary: "#3f4652", muted: "#6b7280" };

interface Props {
  graph: BuiltGraph;
  look: NetworkControls["look"];
  selectedId: string | null;
  visible: boolean;
  onSelect: (id: string | null) => void;
}

function tooltipFor(node: GraphNode): string {
  const line = (label: string, value: string | number) =>
    `<div class="nt-row"><span>${label}</span><strong>${value}</strong></div>`;
  if (node.kind === "outlet" && node.outlet) {
    const o = node.outlet;
    return (
      `<div class="nt-title">${o.domain}</div>` +
      line("Based in", o.home_town ? `${o.home_town}${o.verified ? "" : " (unverified)"}` : "—") +
      line("Reach", o.reach === "statewide" ? "Statewide" : "Local") +
      line("Stories in view", node.value) +
      line("All stories this week", o.stories)
    );
  }
  if (node.kind === "desert") {
    return (
      `<div class="nt-title">${node.name}</div>` +
      `<div class="nt-sub">${node.county}</div>` +
      `<div class="nt-note">No tagged story in the indexed outlets this week</div>`
    );
  }
  return (
    `<div class="nt-title">${node.name}</div>` +
    `<div class="nt-sub">${node.county}</div>` +
    line("Stories in view", node.value)
  );
}

function orderedNodes(graph: BuiltGraph, look: NetworkControls["look"]): GraphNode[] {
  // Circular layout reads best grouped: outlets first, then places by county.
  if (look.layout !== "circular") return graph.nodes;
  return [...graph.nodes].sort((a, b) =>
    a.kind === "outlet" || b.kind === "outlet"
      ? Number(b.kind === "outlet") - Number(a.kind === "outlet")
      : a.countyGeoid.localeCompare(b.countyGeoid) || b.value - a.value,
  );
}

function optionFor(nodes: GraphNode[], graph: BuiltGraph, look: NetworkControls["look"]) {
  const showLabel = (node: GraphNode) =>
    look.labels === "all"
      ? node.kind !== "desert"
      : look.labels === "auto"
        ? node.kind === "outlet" || node.size >= 16
        : false;

  return {
    backgroundColor: "transparent",
    animationDurationUpdate: 500,
    tooltip: {
      trigger: "item",
      confine: true,
      backgroundColor: "#ffffff",
      borderColor: "#dfe3e8",
      borderWidth: 1,
      padding: [10, 12],
      extraCssText: "border-radius:10px; box-shadow:0 8px 24px rgba(16,24,40,.16);",
      textStyle: { color: TEXT.primary, fontSize: 12 },
      formatter: (params: { dataType: string; data: { node?: GraphNode; value?: number } }) => {
        if (params.dataType === "edge") {
          const n = params.data.value ?? 0;
          return `<strong>${n}</strong> ${n === 1 ? "story" : "stories"}`;
        }
        return params.data.node ? tooltipFor(params.data.node) : "";
      },
    },
    series: [
      {
        type: "graph",
        layout: look.layout,
        roam: true,
        draggable: true,
        scaleLimit: { min: 0.25, max: 8 },
        cursor: "pointer",
        // Selection is drawn by ECharts itself, so picking a node never
        // rebuilds the option and the layout never jumps.
        selectedMode: "single",
        select: {
          itemStyle: { borderColor: "#16181d", borderWidth: 2.5 },
          label: { show: true, color: TEXT.primary },
        },
        data: nodes.map((node) => ({
          id: node.id,
          name: node.name,
          value: node.value,
          node,
          symbol: node.kind === "county" ? "diamond" : "circle",
          symbolSize: node.size,
          itemStyle: {
            color: node.colour,
            // A white ring keeps touching nodes apart on the light canvas.
            borderColor: "#ffffff",
            borderWidth: 1,
            shadowBlur: look.glow && node.kind !== "desert" ? Math.min(18, node.size * 0.6) : 0,
            shadowColor: node.colour,
            opacity: node.kind === "desert" ? 0.55 : 1,
          },
          label: {
            show: showLabel(node),
            color: node.kind === "outlet" ? TEXT.primary : TEXT.secondary,
            fontSize: node.kind === "outlet" ? 12 : 10.5,
            fontWeight: node.kind === "outlet" ? 600 : 400,
            position: node.kind === "outlet" ? "top" : "right",
            distance: 5,
            formatter:
              node.kind === "outlet"
                ? node.name.replace(/\.(com|net|org|tv|biz|me)$/, "")
                : undefined,
            textBorderColor: "#ffffff",
            textBorderWidth: 3,
          },
        })),
        links: graph.links.map((link) => ({
          source: link.source,
          target: link.target,
          value: link.value,
          lineStyle: { width: Math.min(6, 0.6 + Math.log2(1 + link.value) * 0.9) },
        })),
        force: {
          repulsion: [70, 420],
          edgeLength: [30, 175],
          gravity: 0.09,
          friction: 0.14,
          layoutAnimation: true,
        },
        circular: { rotateLabel: true },
        lineStyle: { color: "source", opacity: 0.3, curveness: 0.14 },
        emphasis: {
          focus: "adjacency",
          scale: 1.15,
          label: { show: true, color: TEXT.primary },
          lineStyle: { opacity: 0.85, width: 2.2 },
        },
        blur: {
          itemStyle: { opacity: 0.1 },
          lineStyle: { opacity: 0.03 },
          label: { show: false },
        },
        labelLayout: { hideOverlap: true },
      },
    ],
  };
}

export function NetworkCanvas({ graph, look, selectedId, visible, onSelect }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const indexRef = useRef(new Map<string, number>());
  // Read by the hover handlers, which are registered once.
  const graphRef = useRef(graph);
  graphRef.current = graph;
  const flowRef = useRef<StoryFlow | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;
    const chart = echarts.init(containerRef.current, undefined, { renderer: "canvas" });
    chartRef.current = chart;
    chart.on("click", (params) => {
      if (params.dataType === "node")
        onSelectRef.current(String((params.data as { id: string }).id));
    });
    // Clicking empty canvas clears the selection.
    chart.getZr().on("click", (event) => {
      if (!event.target) onSelectRef.current(null);
    });

    const flow = storyFlow(chart);
    flowRef.current = flow;
    chart.on("mouseover", (params) => {
      if (params.dataType !== "node") return;
      const { links, nodes } = graphRef.current;
      const colours = new Map(nodes.map((node) => [node.id, node.colour]));
      const id = String((params.data as { id: string }).id);
      // A link is drawn in its outlet's colour, so its dots are too.
      flow.start(links, linksFor(links, id), (link) => colours.get(link.source) ?? "#6b7280");
    });
    chart.on("mouseout", (params) => {
      if (params.dataType === "node") flow.stop();
    });
    chart.on("globalout", () => flow.stop());
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(containerRef.current);
    return () => {
      observer.disconnect();
      flow.stop();
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const nodes = orderedNodes(graph, look);
    indexRef.current = new Map(nodes.map((node, index) => [node.id, index]));
    // New links mean new edge indexes; dots from the old ones would wander.
    flowRef.current?.stop();
    chartRef.current?.setOption(optionFor(nodes, graph, look) as never, { notMerge: true });
  }, [graph, look]);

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
      // Focus the selection the way hovering does: neighbours lit, the rest dimmed.
      chart.dispatchAction({ type: "highlight", seriesIndex: 0, dataIndex: index });
      chart.dispatchAction({ type: "showTip", seriesIndex: 0, dataIndex: index });
    }
  }, [selectedId, graph, look]);

  // Hidden behind another tab, the container has no size; re-measure on return.
  useEffect(() => {
    if (visible) chartRef.current?.resize();
    else flowRef.current?.stop();
  }, [visible]);

  return <div ref={containerRef} className="network-canvas" />;
}
