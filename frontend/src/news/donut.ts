/**
 * Donut slices for the story breakdown, as SVG paths.
 *
 * Pure, so the geometry is testable without a browser. Slices start at
 * twelve o'clock and run clockwise in the order given; empty groups get no
 * slice, and a hairline gap in the surface colour separates the rest.
 */

export interface Slice {
  id: string;
  path: string;
  /** Share of the whole, 0-1. */
  share: number;
}

const point = (cx: number, cy: number, r: number, angle: number) => [
  cx + r * Math.sin(angle),
  cy - r * Math.cos(angle),
];

export function donutSlices(
  values: { id: string; value: number }[],
  { cx, cy, outer, inner, gap = 0.012 }: { cx: number; cy: number; outer: number; inner: number; gap?: number },
): Slice[] {
  const shown = values.filter((v) => v.value > 0);
  const total = shown.reduce((sum, v) => sum + v.value, 0);
  if (total === 0) return [];
  const slices: Slice[] = [];
  let start = 0;
  for (const { id, value } of shown) {
    const share = value / total;
    const sweep = share * 2 * Math.PI;
    // One slice is a whole ring: two half arcs, since an SVG arc cannot close.
    if (shown.length === 1) {
      const f = (r: number) => `M ${cx} ${cy - r} A ${r} ${r} 0 1 1 ${cx} ${cy + r} A ${r} ${r} 0 1 1 ${cx} ${cy - r} Z`;
      slices.push({ id, share, path: `${f(outer)} ${f(inner)}` });
      break;
    }
    const pad = Math.min(gap, sweep / 4);
    const a0 = start + pad;
    const a1 = start + sweep - pad;
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const [x0, y0] = point(cx, cy, outer, a0);
    const [x1, y1] = point(cx, cy, outer, a1);
    const [x2, y2] = point(cx, cy, inner, a1);
    const [x3, y3] = point(cx, cy, inner, a0);
    const round = (n: number) => Math.round(n * 100) / 100;
    slices.push({
      id,
      share,
      path:
        `M ${round(x0)} ${round(y0)} A ${outer} ${outer} 0 ${large} 1 ${round(x1)} ${round(y1)} ` +
        `L ${round(x2)} ${round(y2)} A ${inner} ${inner} 0 ${large} 0 ${round(x3)} ${round(y3)} Z`,
    });
    start += sweep;
  }
  return slices;
}
