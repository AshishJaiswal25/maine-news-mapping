/**
 * Stories travelling along the graph's links.
 *
 * Hovering a node sends dots along its links, outlet to town, the way a story
 * goes: an outlet's dots fan out to the towns it covers, and a town's arrive
 * from the outlets that cover it. A link's dot is sized by its story count.
 *
 * The dots are drawn on ECharts' own canvas layer and placed every frame from
 * the live edge layout, so they follow each link's curve and stay on it while
 * the force layout settles or the reader pans and zooms.
 */

import * as echarts from "echarts/core";

import { prefersLessMotion } from "../motion";
import type { GraphLink } from "./graph";

export const FLOW = { maxLinks: 60, durationMs: 1600, minRadius: 2.8, maxRadius: 5.2 };

type Point = [number, number];

/** A point at `t` (0 to 1) on the quadratic curve ECharts draws a curved link as. */
export function quadAt(p1: Point, cp: Point, p2: Point, t: number): Point {
  const u = 1 - t;
  return [
    u * u * p1[0] + 2 * u * t * cp[0] + t * t * p2[0],
    u * u * p1[1] + 2 * u * t * cp[1] + t * t * p2[1],
  ];
}

/** The links a hovered node sends dots along, by index, heaviest first. */
export function linksFor(links: GraphLink[], nodeId: string, max = FLOW.maxLinks): number[] {
  return links
    .map((link, index) => ({ link, index }))
    .filter(({ link }) => link.source === nodeId || link.target === nodeId)
    .sort((a, b) => b.link.value - a.link.value)
    .slice(0, max)
    .map(({ index }) => index);
}

/**
 * A dot's opacity along its link. It stays hidden for the first stretch, which
 * is inside the outlet's own circle on a big outlet, fades in once clear of
 * it, and fades out arriving at the town.
 */
export function fadeAt(t: number): number {
  return Math.max(0, Math.min(1, (t - 0.12) / 0.12, (1 - t) / 0.1));
}

/** A dot's radius, by its link's share of the heaviest link's stories. */
export function radiusFor(value: number, heaviest: number): number {
  const share = heaviest > 0 ? Math.sqrt(value / heaviest) : 1;
  return FLOW.minRadius + (FLOW.maxRadius - FLOW.minRadius) * share;
}

interface EdgeLayouts {
  getItemLayout(index: number): Point[] | undefined;
}

/**
 * The graph series' edge layouts: [from, to, control] for each drawn link.
 * Not in ECharts' typed API, so reached defensively; without it the dots
 * simply do not run.
 */
function edgeLayouts(chart: echarts.ECharts): EdgeLayouts | undefined {
  type Model = { getSeriesByIndex(index: number): { getEdgeData?: () => EdgeLayouts } | undefined };
  const model = (chart as unknown as { getModel?: () => Model }).getModel?.();
  return model?.getSeriesByIndex(0)?.getEdgeData?.();
}

export interface StoryFlow {
  start: (links: GraphLink[], indexes: number[], colourOf: (link: GraphLink) => string) => void;
  stop: () => void;
}

export function storyFlow(chart: echarts.ECharts): StoryFlow {
  const zr = chart.getZr();
  let frame = 0;
  let dots: { index: number; circle: echarts.graphic.Circle; offset: number }[] = [];

  function stop() {
    cancelAnimationFrame(frame);
    frame = 0;
    for (const dot of dots) zr.remove(dot.circle);
    dots = [];
  }

  function start(links: GraphLink[], indexes: number[], colourOf: (link: GraphLink) => string) {
    stop();
    if (indexes.length === 0 || prefersLessMotion()) return;
    const heaviest = Math.max(...indexes.map((index) => links[index].value));
    dots = indexes.map((index) => {
      const circle = new echarts.graphic.Circle({
        shape: { cx: -10, cy: -10, r: radiusFor(links[index].value, heaviest) },
        style: {
          fill: colourOf(links[index]),
          stroke: "#ffffff",
          lineWidth: 1.5,
          shadowBlur: 8,
          shadowColor: colourOf(links[index]),
          opacity: 0,
        },
        silent: true,
        z: 1000,
      });
      zr.add(circle);
      // Spread out along their links, so they do not leave in one wave.
      return { index, circle, offset: Math.random() };
    });

    const begin = performance.now();
    const tick = (now: number) => {
      const edges = edgeLayouts(chart);
      if (!edges) return stop();
      for (const dot of dots) {
        const layout = edges.getItemLayout(dot.index);
        if (!layout?.[0] || !layout[1]) continue;
        const [from, to, control] = layout;
        const t = ((now - begin) / FLOW.durationMs + dot.offset) % 1;
        const local = control ? quadAt(from, control, to, t) : quadAt(from, from, to, t);
        const [x, y] = chart.convertToPixel({ seriesIndex: 0 }, local) as number[];
        dot.circle.setShape({ cx: x, cy: y });
        dot.circle.setStyle({ opacity: fadeAt(t) });
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
  }

  return { start, stop };
}
