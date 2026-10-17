/**
 * The Sankey: home county of the newsroom -> county the story is about.
 *
 * Same dark canvas and type scale as the graph. Node ids carry a "from:" /
 * "to:" prefix because a Sankey must be acyclic and Penobscot appears on both
 * sides; labels strip it. Hovering a flow or node fades the rest, matching
 * the graph's focus behaviour.
 */

import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { SankeyChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

import type { BuiltFlow } from "./flow";

echarts.use([SankeyChart, TooltipComponent, CanvasRenderer]);

interface Props {
  flow: BuiltFlow;
  outletsColumn: boolean;
  /** Many nodes per column (town mode): tighter gaps, smaller labels. */
  dense?: boolean;
  visible: boolean;
}

export function FlowCanvas({ flow, outletsColumn, dense = false, visible }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;
    const chart = echarts.init(containerRef.current, undefined, { renderer: "canvas" });
    chartRef.current = chart;
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(containerRef.current);
    return () => {
      observer.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const labels = new Map(flow.nodes.map((node) => [node.id, node.label]));
    const stories = new Map(flow.nodes.map((node) => [node.id, node.stories]));
    const side = (id: string) =>
      id.startsWith("from:") ? "newsrooms in" : id.startsWith("to:") ? "stories about" : "";

    chartRef.current?.setOption(
      {
        backgroundColor: "transparent",
        tooltip: {
          trigger: "item",
          confine: true,
          backgroundColor: "#ffffff",
          borderColor: "#dfe3e8",
          padding: [10, 12],
          extraCssText: "border-radius:10px; box-shadow:0 8px 24px rgba(16,24,40,.16);",
          textStyle: { color: "#16181d", fontSize: 12 },
          formatter: (params: {
            dataType: string;
            data: { source?: string; target?: string; value?: number; id?: string };
            value: number;
          }) => {
            if (params.dataType === "edge") {
              const { source = "", target = "", value = 0 } = params.data;
              return (
                `<div class="nt-title">${labels.get(source)} → ${labels.get(target)}</div>` +
                `<div class="nt-row"><span>Stories</span><strong>${value}</strong></div>`
              );
            }
            const id = params.data.id ?? "";
            const prefix = side(id);
            return (
              `<div class="nt-title">${labels.get(id)}</div>` +
              (prefix ? `<div class="nt-sub">${prefix}</div>` : "") +
              `<div class="nt-row"><span>Stories</span><strong>${stories.get(id) ?? params.value}</strong></div>` +
              (id.startsWith("from:")
                ? `<div class="nt-note">Stories first published here</div>`
                : "")
            );
          },
        },
        series: [
          {
            type: "sankey",
            left: dense ? 136 : 104,
            right: dense ? 160 : outletsColumn ? 150 : 130,
            top: 18,
            bottom: 18,
            nodeWidth: 12,
            nodeGap: dense ? 4 : 9,
            nodeAlign: "justify",
            layoutIterations: 64,
            draggable: true,
            emphasis: { focus: "adjacency" },
            blur: { lineStyle: { opacity: 0.05 }, itemStyle: { opacity: 0.25 } },
            data: flow.nodes.map((node) => ({
              id: node.id,
              name: node.id,
              depth: node.depth,
              itemStyle: { color: node.colour, borderWidth: 0 },
              label: {
                // The first column's names sit outside, left of their bars,
                // so no label is drawn over a flow.
                position: node.depth === 0 ? "left" : "right",
                formatter: node.label,
                color: "#3f4652",
                fontSize: dense ? 10.5 : 11.5,
                fontWeight: node.depth === 1 && outletsColumn ? 400 : 500,
                textBorderColor: "#ffffff",
                textBorderWidth: 2,
              },
            })),
            links: flow.links.map((link) => ({
              source: link.source,
              target: link.target,
              value: link.value,
              lineStyle: { color: link.colour, opacity: 0.38, curveness: 0.55 },
              emphasis: { lineStyle: { opacity: 0.78 } },
            })),
            label: { position: "right", distance: 6 },
            // Tiny nodes in town mode would stack their names; hovering still names them.
            labelLayout: { hideOverlap: true },
          },
        ],
      } as never,
      { notMerge: true },
    );
  }, [flow, outletsColumn, dense]);

  useEffect(() => {
    if (visible) chartRef.current?.resize();
  }, [visible]);

  return <div ref={containerRef} className="network-canvas" />;
}
