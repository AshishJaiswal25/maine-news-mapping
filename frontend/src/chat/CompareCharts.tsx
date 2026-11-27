/**
 * The charts beneath a comparison answer.
 *
 * Every number was counted on the server, by the rules the map uses; the
 * model only chose which charts lead. Each region keeps one colour across the
 * legend, every chart and the map beside the answer, and is always named
 * too, so no chart leans on colour alone. Each chart has its numbers in a
 * table under it as well as in its tooltips.
 *
 * Four forms: bars (one value per region), grouped bars (topics, a bar per
 * region in each), lines (stories a week, a line per region), and stacked
 * bars (residents by desert category, one bar per region, coloured as the
 * desert map colours them).
 */

import { useEffect, useState } from "react";

import type { CompareChart, CompareRegion, Comparison, DesertCategoryId } from "../api/types";
import { DESERT_COLOURS } from "../map/deserts";
import { regionColour } from "../map/regions";
import { formatDay } from "../news/period";
import { axisTicks, weekLabel } from "../news/trend";
import { barPath, chartsInOrder, formatValue, shortName, spreadLabels, unitAfter } from "./compare";

const CHAR = 6; // average width of an 11px label character, for cutting names to fit

interface TipLine {
  key: string;
  value: string;
  label: string;
  swatch?: string;
}

interface Tip {
  x: number;
  y: number;
  head?: string;
  lines: TipLine[];
}

interface ChartProps {
  chart: CompareChart;
  regions: CompareRegion[];
  width: number;
}

export function CompareCharts({ comparison }: { comparison: Comparison }) {
  const { lead, more } = chartsInOrder(comparison);
  return (
    <section className="compare" aria-label={`Comparison: ${comparison.title}`}>
      <ul className="compare-legend">
        {comparison.regions.map((region) => (
          <li key={region.key}>
            <span
              className="compare-swatch"
              style={{ background: regionColour(region.key) }}
              aria-hidden="true"
            />
            <span>
              {region.name}
              {region.kind === "group" && <small>{region.parts.join(", ")}</small>}
            </span>
          </li>
        ))}
      </ul>
      <p className="compare-caption">
        {comparison.window}
        {comparison.topic ? ` · ${comparison.topic} stories only` : ""}
      </p>
      {lead.map((chart) => (
        <Figure key={chart.id} chart={chart} regions={comparison.regions} />
      ))}
      {more.length > 0 && (
        <details className="compare-more">
          <summary>
            {more.length === 1 ? "One more chart" : `${more.length} more charts`}:{" "}
            {more.map((chart) => chart.title.toLowerCase()).join("; ")}
          </summary>
          {more.map((chart) => (
            <Figure key={chart.id} chart={chart} regions={comparison.regions} />
          ))}
        </details>
      )}
    </section>
  );
}

function Figure({ chart, regions }: { chart: CompareChart; regions: CompareRegion[] }) {
  const [box, setBox] = useState<HTMLElement | null>(null);
  const [width, setWidth] = useState(300);

  // Drawn at the bubble's real width, so the text stays the bubble's size.
  useEffect(() => {
    if (!box) return;
    const measure = () => setWidth(Math.max(220, Math.round(box.clientWidth)));
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, [box]);

  const props = { chart, regions, width };
  return (
    <figure className="compare-figure" ref={setBox}>
      <figcaption className="compare-title">{chart.title}</figcaption>
      {chart.form === "bars" && <Bars {...props} />}
      {chart.form === "grouped" && <Grouped {...props} />}
      {chart.form === "lines" && <Lines {...props} />}
      {chart.form === "stacked" && <Stacked {...props} />}
      {chart.note && <p className="compare-note">{chart.note}</p>}
      <NumbersTable chart={chart} regions={regions} />
    </figure>
  );
}

function nameOf(regions: CompareRegion[], key: string): string {
  return regions.find((region) => region.key === key)?.name ?? key;
}

function TipBox({ tip, width }: { tip: Tip | null; width: number }) {
  if (!tip) return null;
  const align = tip.x < 80 ? "start" : tip.x > width - 80 ? "end" : "middle";
  return (
    <div
      className={`trend-tip compare-tip is-${align}`}
      style={{ left: tip.x, top: tip.y }}
      aria-hidden="true"
    >
      {tip.head && <span className="compare-tip-head">{tip.head}</span>}
      {tip.lines.map((line) => (
        <span key={line.key} className="compare-tip-line">
          {line.swatch && <i style={{ background: line.swatch }} />}
          <strong>{line.value}</strong> {line.label}
        </span>
      ))}
    </div>
  );
}

// --- bars: one value per region ------------------------------------------------

const ROW = 24;
const BAR = 14;

function Bars({ chart, regions, width }: ChartProps) {
  const [active, setActive] = useState<number | null>(null);
  const label = Math.min(118, Math.round(width * 0.34));
  const plot = Math.max(40, width - label - 52);
  const values = chart.series.map((series) => series.values[0] ?? 0);
  const max = Math.max(...values) || 1;
  const height = chart.series.length * ROW;
  const widthOf = (value: number) => (value / max) * plot;

  const tip: Tip | null =
    active === null
      ? null
      : {
          x: label + widthOf(values[active]),
          y: active * ROW + 2,
          lines: [
            {
              key: "value",
              value: formatValue(chart.series[active].values[0], chart.unit),
              label: unitAfter(chart.series[active].values[0], chart.unit),
            },
          ],
          head: nameOf(regions, chart.series[active].region),
        };

  return (
    <div className="compare-plot">
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}
        role="group"
        aria-label={chart.title}
      >
        <line className="trend-baseline" x1={label} x2={label} y1={0} y2={height} />
        {chart.series.map((series, index) => {
          const y = index * ROW + (ROW - BAR) / 2;
          const name = nameOf(regions, series.region);
          const value = values[index];
          const faded = active !== null && active !== index;
          return (
            <g key={series.region}>
              <text className="compare-label" x={label - 8} y={y + BAR / 2 + 4} textAnchor="end">
                {shortName(name, Math.floor((label - 10) / CHAR))}
              </text>
              <path
                d={barPath(label, y, widthOf(value), BAR)}
                fill={regionColour(series.region)}
                opacity={faded ? 0.5 : 1}
              />
              <text className="compare-value" x={label + widthOf(value) + 6} y={y + BAR / 2 + 4}>
                {formatValue(series.values[0], chart.unit)}
              </text>
              <rect
                className="trend-hit"
                x={0}
                y={index * ROW}
                width={width}
                height={ROW}
                tabIndex={0}
                role="img"
                aria-label={`${name}: ${formatValue(series.values[0], chart.unit)} ${unitAfter(series.values[0], chart.unit)}`}
                onPointerEnter={() => setActive(index)}
                onPointerLeave={() => setActive(null)}
                onFocus={() => setActive(index)}
                onBlur={() => setActive(null)}
              />
            </g>
          );
        })}
      </svg>
      <TipBox tip={tip} width={width} />
    </div>
  );
}

// --- grouped bars: one group per category, a bar per region --------------------

const CATEGORY_LINE = 16;
const THIN = 7;
const THIN_GAP = 2;
const GROUP_GAP = 10;
const AXIS = 16;

function Grouped({ chart, regions, width }: ChartProps) {
  const [active, setActive] = useState<number | null>(null);
  const count = chart.series.length;
  const group = CATEGORY_LINE + count * (THIN + THIN_GAP) - THIN_GAP + GROUP_GAP;
  const height = chart.categories.length * group + AXIS;
  const right = 10;
  const plot = width - right;
  const ticks = axisTicks(
    Math.max(...chart.series.flatMap((series) => series.values.map((v) => v ?? 0))),
  );
  const top = ticks[ticks.length - 1];
  const xOf = (value: number) => (value / top) * plot;
  const plotBottom = height - AXIS;

  const tip: Tip | null =
    active === null
      ? null
      : {
          x: Math.max(...chart.series.map((series) => xOf(series.values[active] ?? 0))),
          y: active * group + CATEGORY_LINE,
          head: chart.categories[active],
          lines: [...chart.series]
            .sort((a, b) => (b.values[active] ?? 0) - (a.values[active] ?? 0))
            .map((series) => ({
              key: series.region,
              value: formatValue(series.values[active], chart.unit),
              label: nameOf(regions, series.region),
              swatch: regionColour(series.region),
            })),
        };

  return (
    <div className="compare-plot">
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}
        role="group"
        aria-label={chart.title}
      >
        {ticks.map((tick) => (
          <g key={tick}>
            <line
              className={tick === 0 ? "trend-baseline" : "trend-grid"}
              x1={xOf(tick)}
              x2={xOf(tick)}
              y1={0}
              y2={plotBottom}
            />
            <text
              className="trend-tick"
              x={xOf(tick)}
              y={height - 3}
              textAnchor={tick === 0 ? "start" : tick === top ? "end" : "middle"}
            >
              {tick}%
            </text>
          </g>
        ))}
        {chart.categories.map((category, index) => {
          const y0 = index * group;
          const faded = active !== null && active !== index;
          const description = chart.series
            .map(
              (series) =>
                `${nameOf(regions, series.region)} ${formatValue(series.values[index], chart.unit)}`,
            )
            .join(", ");
          return (
            <g key={category}>
              <text className="compare-category" x={2} y={y0 + 11}>
                {category}
              </text>
              {chart.series.map((series, row) => (
                <path
                  key={series.region}
                  d={barPath(
                    0,
                    y0 + CATEGORY_LINE + row * (THIN + THIN_GAP),
                    xOf(series.values[index] ?? 0),
                    THIN,
                    3,
                  )}
                  fill={regionColour(series.region)}
                  opacity={faded ? 0.5 : 1}
                />
              ))}
              <rect
                className="trend-hit"
                x={0}
                y={y0}
                width={width}
                height={group}
                tabIndex={0}
                role="img"
                aria-label={`${category}: ${description}`}
                onPointerEnter={() => setActive(index)}
                onPointerLeave={() => setActive(null)}
                onFocus={() => setActive(index)}
                onBlur={() => setActive(null)}
              />
            </g>
          );
        })}
      </svg>
      <TipBox tip={tip} width={width} />
    </div>
  );
}

// --- lines: stories a week, a line per region ------------------------------------

const LINE_HEIGHT = 156;
const LINE_PAD = { top: 10, bottom: 20, left: 34 };

function Lines({ chart, regions, width }: ChartProps) {
  const [active, setActive] = useState<number | null>(null);
  const endRoom = Math.min(104, Math.round(width * 0.3));
  const count = chart.categories.length;
  const plotWidth = width - LINE_PAD.left - endRoom;
  const plotHeight = LINE_HEIGHT - LINE_PAD.top - LINE_PAD.bottom;
  const ticks = axisTicks(
    Math.max(...chart.series.flatMap((series) => series.values.map((v) => v ?? 0))),
  );
  const top = ticks[ticks.length - 1];
  const step = count > 1 ? plotWidth / (count - 1) : plotWidth;
  const xOf = (index: number) => LINE_PAD.left + (count > 1 ? index * step : plotWidth / 2);
  const yOf = (value: number) => LINE_PAD.top + plotHeight - (value / top) * plotHeight;
  const last = count - 1;
  const ends = spreadLabels(
    chart.series.map((series) => yOf(series.values[last] ?? 0)),
    12,
    LINE_PAD.top + 4,
    LINE_PAD.top + plotHeight,
  );
  const labelled = new Set([0, last, ...(count >= 5 ? [Math.round(last / 2)] : [])]);
  const weekOf = (index: number) =>
    weekLabel({ start: chart.categories[index], end: chart.category_ids[index] });

  const tip: Tip | null =
    active === null
      ? null
      : {
          x: xOf(active),
          y: Math.min(...chart.series.map((series) => yOf(series.values[active] ?? 0))) - 8,
          head: weekOf(active),
          lines: [...chart.series]
            .sort((a, b) => (b.values[active] ?? 0) - (a.values[active] ?? 0))
            .map((series) => ({
              key: series.region,
              value: formatValue(series.values[active], chart.unit),
              label: nameOf(regions, series.region),
              swatch: regionColour(series.region),
            })),
        };

  return (
    <div className="compare-plot">
      <svg width={width} height={LINE_HEIGHT} viewBox={`0 0 ${width} ${LINE_HEIGHT}`}
        role="group"
        aria-label={chart.title}
      >
        {ticks.map((tick) => (
          <g key={tick}>
            <line
              className={tick === 0 ? "trend-baseline" : "trend-grid"}
              x1={LINE_PAD.left}
              x2={LINE_PAD.left + plotWidth}
              y1={yOf(tick)}
              y2={yOf(tick)}
            />
            <text className="trend-tick" x={LINE_PAD.left - 6} y={yOf(tick) + 3.5} textAnchor="end">
              {tick.toLocaleString()}
            </text>
          </g>
        ))}
        {chart.categories.map((start, index) =>
          labelled.has(index) ? (
            <text
              key={start}
              className="trend-tick"
              x={xOf(index)}
              y={LINE_HEIGHT - 5}
              textAnchor={index === 0 ? "start" : index === last ? "end" : "middle"}
            >
              {formatDay(start)}
            </text>
          ) : null,
        )}
        {active !== null && (
          <line
            className="compare-crosshair"
            x1={xOf(active)}
            x2={xOf(active)}
            y1={LINE_PAD.top}
            y2={LINE_PAD.top + plotHeight}
          />
        )}
        {chart.series.map((series) => (
          <path
            key={series.region}
            className="compare-line"
            d={series.values
              .map((value, index) => `${index ? "L" : "M"}${xOf(index)},${yOf(value ?? 0)}`)
              .join(" ")}
            stroke={regionColour(series.region)}
          />
        ))}
        {/* Direct labels at the line ends, nudged apart where lines end close. */}
        {chart.series.map((series, index) => (
          <g key={series.region}>
            <line
              x1={xOf(last) + 5}
              x2={xOf(last) + 13}
              y1={ends[index]}
              y2={ends[index]}
              stroke={regionColour(series.region)}
              strokeWidth={2}
            />
            <text className="compare-label" x={xOf(last) + 17} y={ends[index] + 3.5}>
              {shortName(nameOf(regions, series.region), Math.floor((endRoom - 20) / CHAR))}
            </text>
          </g>
        ))}
        {active !== null &&
          chart.series.map((series) => (
            <circle
              key={series.region}
              cx={xOf(active)}
              cy={yOf(series.values[active] ?? 0)}
              r={4}
              fill={regionColour(series.region)}
              stroke="#ffffff"
              strokeWidth={2}
            />
          ))}
        {chart.categories.map((start, index) => (
          <rect
            key={start}
            className="trend-hit"
            x={xOf(index) - step / 2}
            y={LINE_PAD.top}
            width={step}
            height={plotHeight + LINE_PAD.bottom}
            tabIndex={0}
            role="img"
            aria-label={`${weekOf(index)}: ${chart.series
              .map(
                (series) =>
                  `${nameOf(regions, series.region)} ${formatValue(series.values[index], chart.unit)}`,
              )
              .join(", ")}`}
            onPointerEnter={() => setActive(index)}
            onPointerLeave={() => setActive(null)}
            onFocus={() => setActive(index)}
            onBlur={() => setActive(null)}
          />
        ))}
      </svg>
      <TipBox tip={tip} width={width} />
    </div>
  );
}

// --- stacked bars: residents by desert category, a bar per region ---------------

const SEGMENT_GAP = 2;

function Stacked({ chart, regions, width }: ChartProps) {
  const [active, setActive] = useState<{ row: number; segment: number } | null>(null);
  const label = Math.min(118, Math.round(width * 0.34));
  const plot = Math.max(40, width - label - 8);
  const height = chart.series.length * ROW;
  const colourOf = (index: number) =>
    DESERT_COLOURS[chart.category_ids[index] as DesertCategoryId] ?? "#bdbdbd";

  const layout = chart.series.map((series) => {
    let x = label;
    const nonzero = series.values.map((value) => (value ?? 0) > 0);
    const lastShown = nonzero.lastIndexOf(true);
    return series.values.map((value, index) => {
      const full = ((value ?? 0) / 100) * plot;
      const size = index === lastShown ? full : Math.max(0, full - SEGMENT_GAP);
      const segment = { x, width: size, value, last: index === lastShown };
      x += full;
      return segment;
    });
  });

  const tip: Tip | null =
    active === null
      ? null
      : (() => {
          const segment = layout[active.row][active.segment];
          const series = chart.series[active.row];
          return {
            x: segment.x + segment.width / 2,
            y: active.row * ROW + 2,
            head: nameOf(regions, series.region),
            lines: [
              {
                key: "value",
                value: formatValue(segment.value, chart.unit),
                label: `of residents: ${chart.categories[active.segment].toLowerCase()}`,
                swatch: colourOf(active.segment),
              },
            ],
          };
        })();

  const present = chart.categories
    .map((category, index) => ({ category, index }))
    .filter(({ index }) => chart.series.some((series) => (series.values[index] ?? 0) > 0));

  return (
    <div className="compare-plot">
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}
        role="group"
        aria-label={chart.title}
      >
        {chart.series.map((series, row) => {
          const y = row * ROW + (ROW - BAR) / 2;
          const name = nameOf(regions, series.region);
          return (
            <g key={series.region}>
              {/* The region's own colour beside its name: here the fills are categories. */}
              <circle cx={label - 8} cy={y + BAR / 2} r={3.5} fill={regionColour(series.region)} />
              <text className="compare-label" x={label - 16} y={y + BAR / 2 + 4} textAnchor="end">
                {shortName(name, Math.floor((label - 18) / CHAR))}
              </text>
              {layout[row].map((segment, index) =>
                segment.width > 0 ? (
                  <path
                    key={chart.category_ids[index]}
                    d={
                      segment.last
                        ? barPath(segment.x, y, segment.width, BAR)
                        : `M${segment.x},${y} h${segment.width} v${BAR} h${-segment.width} Z`
                    }
                    fill={colourOf(index)}
                    opacity={active !== null && (active.row !== row || active.segment !== index) ? 0.55 : 1}
                    tabIndex={0}
                    role="img"
                    aria-label={`${name}: ${formatValue(segment.value, chart.unit)} of residents, ${chart.categories[index].toLowerCase()}`}
                    onPointerEnter={() => setActive({ row, segment: index })}
                    onPointerLeave={() => setActive(null)}
                    onFocus={() => setActive({ row, segment: index })}
                    onBlur={() => setActive(null)}
                    className="compare-segment"
                  />
                ) : null,
              )}
            </g>
          );
        })}
      </svg>
      <TipBox tip={tip} width={width} />
      <ul className="compare-keys">
        {present.map(({ category, index }) => (
          <li key={category}>
            <span className="compare-swatch" style={{ background: colourOf(index) }} />
            {category}
          </li>
        ))}
      </ul>
    </div>
  );
}

// --- the numbers under each chart ---------------------------------------------

function NumbersTable({ chart, regions }: { chart: CompareChart; regions: CompareRegion[] }) {
  const names = chart.series.map((series) => nameOf(regions, series.region));
  let head: string[];
  let body: { label: string; cells: string[] }[];
  if (chart.form === "bars") {
    head = ["", chart.unit];
    body = chart.series.map((series, index) => ({
      label: names[index],
      cells: [formatValue(series.values[0], chart.unit)],
    }));
  } else {
    head = [chart.form === "lines" ? "Week" : "", ...names];
    body = chart.categories.map((category, index) => ({
      label:
        chart.form === "lines"
          ? weekLabel({ start: category, end: chart.category_ids[index] })
          : category,
      cells: chart.series.map((series) => formatValue(series.values[index], chart.unit)),
    }));
  }
  return (
    <details className="trend-table compare-table">
      <summary>Numbers</summary>
      <table>
        <thead>
          <tr>
            {head.map((cell, index) => (
              <th key={`${cell}-${index}`} scope="col">
                {cell}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {body.map((row) => (
            <tr key={row.label}>
              <th scope="row">{row.label}</th>
              {row.cells.map((cell, index) => (
                <td key={index}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}
