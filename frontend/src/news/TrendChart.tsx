/**
 * Stories a week across the whole window, for the place selected on the News
 * map or for all of Maine, with one line saying how the latest full weeks
 * compare with the weeks before them.
 *
 * Always the whole window, whatever the date boxes say: a narrowed range is
 * shaded on it instead, so the days the map shows can be seen against the
 * weeks around them. The weeks are counted by the rules the map and the story
 * list use, so the shaded columns add up to the count beside the map.
 *
 * The newest week is the one the daily update is still filling, so it is
 * drawn lighter and labelled "so far" rather than read as a fall; the oldest
 * is lighter too when the window began partway through it. Every number is in
 * the table under the chart as well as in the tooltips.
 */

import { useEffect, useState } from "react";

import type { NewsPeriod, NewsTrend } from "../api/types";
import { formatDay, hasPeriod } from "./period";
import {
  axisTicks,
  changeSentence,
  columnPath,
  labelledWeeks,
  partialNote,
  periodSlots,
  weekLabel,
} from "./trend";

const HEIGHT = 132;
const PAD = { top: 12, right: 6, bottom: 22, left: 34 };
const MAX_COLUMN = 24;
// The map's blue for full weeks, a lighter step of it for cut ones; checked
// as an ordinal pair against the panel's background.
const FILL = { full: "#1c5cab", fullHover: "#3171c2", part: "#6fa3e8", partHover: "#88b4ee" };

interface Props {
  trend: NewsTrend | null;
  /** A newer trend is on its way: the last one stays, dimmed, until it lands. */
  loading: boolean;
  period: NewsPeriod;
  heading: string;
}

export function TrendChart({ trend, loading, period, heading }: Props) {
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(308);
  const [active, setActive] = useState<number | null>(null);

  // Drawn at the panel's real width, so its text stays the size of the
  // panel's on any screen.
  useEffect(() => {
    if (!box) return;
    const measure = () => setWidth(Math.max(220, Math.round(box.clientWidth)));
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, [box]);

  if (!trend || trend.weeks.length === 0 || trend.total === 0) return null;

  const weeks = trend.weeks;
  const count = weeks.length;
  const plotWidth = width - PAD.left - PAD.right;
  const plotHeight = HEIGHT - PAD.top - PAD.bottom;
  const slot = plotWidth / count;
  const column = Math.min(MAX_COLUMN, Math.max(4, slot - 6));
  const ticks = axisTicks(Math.max(...weeks.map((week) => week.stories)));
  const top = ticks[ticks.length - 1];
  const yOf = (value: number) => PAD.top + plotHeight - (value / top) * plotHeight;
  const centre = (index: number) => PAD.left + (index + 0.5) * slot;
  const labelled = labelledWeeks(count, slot);
  const bounds = trend.window ?? { start: weeks[0].start, end: weeks[count - 1].end };
  const shade = periodSlots(weeks, period, bounds);
  const describe = (index: number) => {
    const week = weeks[index];
    const note = partialNote(week, index === count - 1);
    return `${weekLabel(week)}: ${week.stories.toLocaleString()} ${week.stories === 1 ? "story" : "stories"}${note ? `, ${note}` : ""}`;
  };

  const hovered = active === null ? null : weeks[active];
  const tipLeft = active === null ? 0 : centre(active);
  const tipAlign = tipLeft < 70 ? "start" : tipLeft > width - 70 ? "end" : "middle";

  return (
    <div className={`trend${loading ? " is-loading" : ""}`} ref={setBox}>
      <h3 className="news-subhead">{heading}</h3>
      <p className="trend-change">{changeSentence(trend.change)}</p>
      <div className="trend-plot">
        <svg
          width={width}
          height={HEIGHT}
          viewBox={`0 0 ${width} ${HEIGHT}`}
          role="group"
          aria-label={`${heading}. ${changeSentence(trend.change)}`}
        >
          {shade && (
            <rect
              className="trend-band"
              x={PAD.left + shade.from * slot}
              y={PAD.top}
              width={(shade.to - shade.from) * slot}
              height={plotHeight}
            />
          )}
          {ticks.map((tick) => (
            <g key={tick}>
              <line
                className={tick === 0 ? "trend-baseline" : "trend-grid"}
                x1={PAD.left}
                x2={width - PAD.right}
                y1={yOf(tick)}
                y2={yOf(tick)}
              />
              <text className="trend-tick" x={PAD.left - 6} y={yOf(tick) + 3.5} textAnchor="end">
                {tick.toLocaleString()}
              </text>
            </g>
          ))}
          {weeks.map((week, index) => {
            const height = (week.stories / top) * plotHeight;
            const hot = index === active;
            const fill = week.partial
              ? hot
                ? FILL.partHover
                : FILL.part
              : hot
                ? FILL.fullHover
                : FILL.full;
            return (
              <path
                key={week.start}
                d={columnPath(centre(index) - column / 2, yOf(week.stories), column, height)}
                fill={fill}
              />
            );
          })}
          {weeks.map((week, index) =>
            labelled.has(index) ? (
              <text
                key={week.start}
                className="trend-tick"
                x={centre(index)}
                y={HEIGHT - 6}
                textAnchor="middle"
              >
                {week.partial && index === count - 1 ? "so far" : formatDay(week.start)}
              </text>
            ) : null,
          )}
          {/* Each week's whole slot is its hover target, label band included. */}
          {weeks.map((week, index) => (
            <rect
              key={week.start}
              className="trend-hit"
              x={PAD.left + index * slot}
              y={PAD.top}
              width={slot}
              height={plotHeight + PAD.bottom}
              tabIndex={0}
              role="img"
              aria-label={describe(index)}
              onPointerEnter={() => setActive(index)}
              onPointerLeave={() => setActive(null)}
              onFocus={() => setActive(index)}
              onBlur={() => setActive(null)}
            />
          ))}
        </svg>
        {hovered && active !== null && (
          <div
            className={`trend-tip is-${tipAlign}`}
            style={{ left: tipLeft, top: yOf(hovered.stories) - 6 }}
            aria-hidden="true"
          >
            <strong>
              {hovered.stories.toLocaleString()} {hovered.stories === 1 ? "story" : "stories"}
            </strong>
            <span>{weekLabel(hovered)}</span>
            {hovered.partial && <span>{partialNote(hovered, active === count - 1)}</span>}
          </div>
        )}
      </div>
      {hasPeriod(period) && shade && (
        <p className="trend-note">Shaded: the days the map is showing.</p>
      )}
      <details className="trend-table">
        <summary>Weekly numbers</summary>
        <table>
          <tbody>
            {weeks.map((week, index) => {
              const note = partialNote(week, index === count - 1);
              return (
                <tr key={week.start}>
                  <th scope="row">
                    {weekLabel(week)}
                    {note && <small> ({note})</small>}
                  </th>
                  <td>{week.stories.toLocaleString()}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </details>
    </div>
  );
}
