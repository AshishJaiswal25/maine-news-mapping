/**
 * The date range under the town search on the News map, and under the search
 * in the Network tab's toolbar.
 *
 * Two date boxes, typed into or picked from the browser's calendar, narrow
 * the maps, graphs, lists and counts to the stories published between them.
 * Either may be left empty: from a day on, or up to one. The calendar offers
 * only the window's days. Both tabs share one range, so each box also follows
 * a change made in the other.
 *
 * A change is applied once the boxes have held still for a moment, so typing a
 * date does not fetch at every digit, and a box still being filled in, or a
 * range that does not read, leaves the views as they were.
 */

import { useEffect, useState } from "react";

import type { NewsPeriod, NewsWindow } from "../api/types";
import { ALL_DAYS, hasPeriod, readPeriod } from "./period";

interface Props {
  bounds: Pick<NewsWindow, "start" | "end">;
  value: NewsPeriod;
  onChange: (period: NewsPeriod) => void;
  /** One row with no heading, for a toolbar. */
  compact?: boolean;
}

const SETTLE_MS = 400;

export function DateRange({ bounds, value, onChange, compact = false }: Props) {
  const [start, setStart] = useState(value.start ?? "");
  const [end, setEnd] = useState(value.end ?? "");
  // A box with part of a date in it reads as empty; this tells the two apart.
  const [partial, setPartial] = useState({ start: false, end: false });

  const reading = readPeriod(start, end, bounds);
  const filling = partial.start || partial.end;
  const next = filling ? null : reading.period;

  // A range set from the other tab's box, or cleared there: show it here.
  useEffect(() => {
    if (reading.period?.start === value.start && reading.period?.end === value.end) return;
    setStart(value.start ?? "");
    setEnd(value.end ?? "");
    setPartial({ start: false, end: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value.start, value.end]);

  useEffect(() => {
    if (next === null || (next.start === value.start && next.end === value.end)) return;
    const timer = setTimeout(() => onChange(next), SETTLE_MS);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [next?.start, next?.end, value.start, value.end]);

  function clear() {
    setStart("");
    setEnd("");
    setPartial({ start: false, end: false });
    onChange(ALL_DAYS);
  }

  const field = (bound: "start" | "end") => {
    const isStart = bound === "start";
    return (
      <label>
        <span>{isStart ? "From" : "To"}</span>
        <input
          type="date"
          aria-label={isStart ? "First day of stories" : "Last day of stories"}
          min={isStart ? bounds.start : start || bounds.start}
          max={isStart ? end || bounds.end : bounds.end}
          value={isStart ? start : end}
          onChange={(event) => {
            const { value: day, validity } = event.target;
            (isStart ? setStart : setEnd)(day);
            setPartial((current) => ({ ...current, [bound]: day === "" && validity.badInput }));
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && next !== null) onChange(next);
          }}
        />
      </label>
    );
  };

  const clearButton = (hasPeriod(value) || start || end) && (
    <button type="button" className="date-range-clear" onClick={clear}>
      All days
    </button>
  );

  return (
    <div
      className={`date-range${compact ? " is-compact" : ""}${hasPeriod(value) ? " is-set" : ""}`}
      role="group"
      aria-label="Dates of the stories shown"
    >
      {!compact && (
        <div className="date-range-head">
          <span>Stories published</span>
          {clearButton}
        </div>
      )}
      <div className="date-range-fields">
        {field("start")}
        {field("end")}
        {compact && clearButton}
      </div>
      {!filling && reading.error && (
        <p className="date-range-error" role="status">
          {reading.error}
        </p>
      )}
    </div>
  );
}
