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
 * Nothing changes until the reader presses Apply, or Enter in a box. Applying
 * as the boxes changed narrowed the map to "from Nov 3 on" while the reader
 * was still on their way to the second date, which read as the wrong answer.
 * Apply is lit only while the boxes hold a range that differs from the one
 * shown; a box still being filled in, or a range that does not read, leaves it
 * dark. "All days" clears at once, since there is nothing left to choose.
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

export function DateRange({ bounds, value, onChange, compact = false }: Props) {
  const [start, setStart] = useState(value.start ?? "");
  const [end, setEnd] = useState(value.end ?? "");
  // A box with part of a date in it reads as empty; this tells the two apart.
  const [partial, setPartial] = useState({ start: false, end: false });

  const reading = readPeriod(start, end, bounds);
  const filling = partial.start || partial.end;
  const next = filling ? null : reading.period;
  // The boxes hold a range the views are not showing yet.
  const pending = next !== null && (next.start !== value.start || next.end !== value.end);

  // A range set from the other tab's box, or cleared there: show it here.
  useEffect(() => {
    if (reading.period?.start === value.start && reading.period?.end === value.end) return;
    setStart(value.start ?? "");
    setEnd(value.end ?? "");
    setPartial({ start: false, end: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value.start, value.end]);

  function apply() {
    if (pending && next !== null) onChange(next);
  }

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
            if (event.key === "Enter") apply();
          }}
        />
      </label>
    );
  };

  const applyButton = (
    <button type="button" className="date-range-apply" onClick={apply} disabled={!pending}>
      Apply
    </button>
  );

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
        {compact && applyButton}
        {compact && clearButton}
      </div>
      {!compact && <div className="date-range-actions">{applyButton}</div>}
      {!filling && reading.error && (
        <p className="date-range-error" role="status">
          {reading.error}
        </p>
      )}
    </div>
  );
}
