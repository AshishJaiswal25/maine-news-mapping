/**
 * One turn in the conversation.
 *
 * An assistant message keeps its own MapSpec, so the restore chip re-applies a
 * stored object rather than re-asking the question. Questions are billable;
 * scrolling back through them must not be.
 */

import Markdown, { type Components } from "react-markdown";

import type { Answer, CompareRegion, FocusPlace } from "../api/types";
import { hasMapContent } from "../map/applySpec";
import { regionColour } from "../map/regions";
import { CompareCharts } from "./CompareCharts";
import { sideBySide } from "./compare";
import { useReveal } from "./useReveal";

export interface Turn {
  id: string;
  role: "user" | "assistant";
  text: string;
  answer?: Answer;
  error?: string;
}

interface Props {
  turn: Turn;
  isActiveMap: boolean;
  onRestoreMap: (turn: Turn) => void;
  /** Flies the map to one of the answer's places. */
  onFlyTo: (turn: Turn, place: FocusPlace) => void;
}

// Links open away from the app and cannot refer it traffic.
const MARKDOWN: Components = {
  a: ({ ...props }) => <a {...props} target="_blank" rel="noopener noreferrer nofollow" />,
};

/**
 * What the model said from its own knowledge rather than the project's data,
 * set apart and tagged so it can never be read as a finding of the map.
 */
function GeneralKnowledge({ text, revealing }: { text: string; revealing: boolean }) {
  return (
    <aside className="general-knowledge" aria-label="General knowledge, not from this project's data">
      <div className="general-knowledge-head">
        <span className="general-knowledge-tag">General knowledge</span>
        <span className="general-knowledge-note">Not from this project's data</span>
      </div>
      <div className="prose">
        <Markdown components={MARKDOWN}>{text}</Markdown>
        {revealing && <span className="caret" />}
      </div>
    </aside>
  );
}

export function Message({ turn, isActiveMap, onRestoreMap, onFlyTo }: Props) {
  // An answer the data said nothing about is general knowledge alone; that
  // text is what reveals. Otherwise the data's prose reveals, and any general
  // knowledge follows it once it has.
  const general = turn.answer?.general_knowledge?.trim() ?? "";
  const generalOnly = !turn.text.trim() && general !== "";

  // Called unconditionally: hooks cannot sit behind the early returns below.
  // A user turn or an error passes empty text and nothing animates.
  const animatable = turn.role === "assistant" && !turn.error;
  const [revealed, revealing] = useReveal(
    turn.id,
    animatable ? (generalOnly ? general : turn.text) : "",
    animatable,
  );

  if (turn.role === "user") {
    return (
      <div className="turn turn-user">
        <div className="bubble">{turn.text}</div>
      </div>
    );
  }

  if (turn.error) {
    return (
      <div className="turn turn-assistant">
        <div className="bubble bubble-error">{turn.error}</div>
      </div>
    );
  }

  const answer = turn.answer;

  return (
    <div className="turn turn-assistant">
      <div className="bubble">
        {/* The model writes markdown - bulleted findings with bold leads - and
            rendering it raw shows the reader literal asterisks. react-markdown
            builds React elements rather than setting innerHTML, so there is no
            injection surface even though the text comes from a model.

            Partially revealed markdown renders harmlessly: an unclosed "**"
            stays literal until the closing pair arrives. */}
        {generalOnly ? (
          <GeneralKnowledge text={revealed} revealing={revealing} />
        ) : (
          <div className="prose">
            <Markdown components={MARKDOWN}>{revealed}</Markdown>
            {revealing && <span className="caret" />}
          </div>
        )}

        {/* Everything below waits for the prose to finish, so the layout does
            not jump under a reader mid-sentence. */}
        {!revealing && answer && (
          <>
            {general && !generalOnly && <GeneralKnowledge text={general} revealing={false} />}

            {/* The prose already explains what could not be answered; the
                reason stands on its own only when there is no prose to carry it. */}
            {answer.unanswerable_reason && !answer.text.trim() && !general && (
              <p className="unanswerable">{answer.unanswerable_reason}</p>
            )}

            {/* The places the answer is about, above any table so they are in
                reach without scrolling. Each flies the map there. */}
            {answer.focus && answer.focus.length > 0 && (
              <div className="place-chips">
                {answer.focus.map((place, index) => (
                  <button
                    key={place.geoid}
                    type="button"
                    className="place-chip"
                    style={{ animationDelay: `${index * 70}ms` }}
                    title={`Show ${place.name} on the map`}
                    onClick={() => onFlyTo(turn, place)}
                  >
                    <span className="place-chip-pin" aria-hidden="true" />
                    {place.name}
                    {place.stories !== null && (
                      <em>
                        {place.stories} {place.stories === 1 ? "story" : "stories"}
                      </em>
                    )}
                  </button>
                ))}
              </div>
            )}

            {/* A comparison's charts, then its rows turned on their side: one
                row per measure, a column per place. */}
            {answer.comparison && <CompareCharts comparison={answer.comparison} />}

            {answer.rows.length > 0 &&
              (answer.comparison && sideBySide(answer.rows, answer.comparison.regions) ? (
                <SideBySide rows={answer.rows} regions={answer.comparison.regions} />
              ) : (
                <RowTable rows={answer.rows} />
              ))}

            {/* A status while this answer is the one on the map, so it never
                looks like a button that does nothing; a button once another
                answer has replaced it. */}
            {hasMapContent(answer.map_spec) &&
              (isActiveMap ? (
                <p className="map-status">
                  <span aria-hidden="true">●</span> On the map: {answer.map_spec.title}
                </p>
              ) : (
                <button type="button" className="restore-map" onClick={() => onRestoreMap(turn)}>
                  ↻ Show this on the map
                </button>
              ))}

            {answer.fetches.length > 0 && (
              <details className="provenance">
                <summary>How this was answered</summary>
                <ul>
                  {answer.fetches.map((record, index) => (
                    <li key={`${record.fetch}-${index}`}>
                      <code>{record.fetch}</code>
                      {Object.keys(record.arguments).length > 0 && (
                        <span className="args"> {JSON.stringify(record.arguments)}</span>
                      )}
                      <span className="rows"> → {record.row_count} rows</span>
                      {record.note && <div className="fetch-note">{record.note}</div>}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </>
        )}
      </div>
    </div>
  );
}

/** A comparison's numbers, a column per region under its colour and name. */
function SideBySide({
  rows,
  regions,
}: {
  rows: Record<string, unknown>[];
  regions: CompareRegion[];
}) {
  const measures = sideBySide(rows, regions) ?? [];
  return (
    <details className="compare-side" open={false}>
      <summary>All the numbers, side by side</summary>
      <div className="row-table-wrap">
        <table className="row-table">
          <thead>
            <tr>
              <th />
              {regions.map((region) => (
                <th key={region.key} scope="col">
                  <span
                    className="compare-swatch"
                    style={{ background: regionColour(region.key) }}
                    aria-hidden="true"
                  />
                  {region.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {measures.map((measure) => (
              <tr key={measure.measure}>
                <th scope="row">{measure.measure}</th>
                {measure.values.map((value, index) => (
                  <td key={regions[index].key}>{value}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

/** The rows behind an answer, so a reader can check the prose against the data. */
function RowTable({ rows }: { rows: Record<string, unknown>[] }) {
  const allColumns = Array.from(new Set(rows.flatMap((row) => Object.keys(row))));

  // A column holding one value across every row carries no per-row information
  // and costs a lot of width. Provenance is the usual case: it belongs on each
  // row in the data, so exports stay self-describing, but repeating "Media
  // Cloud archive" 68 times on screen crowds out the columns a reader needs.
  // Shown once beneath the table instead, so nothing is lost.
  const constant: [string, string][] = [];
  const columns: string[] = [];
  for (const column of allColumns) {
    const distinct = new Set(rows.map((row) => formatCell(row[column])));
    if (rows.length > 1 && distinct.size === 1) {
      constant.push([column, [...distinct][0]]);
    } else {
      columns.push(column);
    }
  }

  const shown = rows.slice(0, 25);

  return (
    <div className="row-table-wrap">
      <table className="row-table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column}>{column.replace(/_/g, " ")}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {shown.map((row, index) => (
            <tr key={index}>
              {columns.map((column) => (
                <td key={column}>{renderCell(row[column])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>

      {rows.length > shown.length && (
        <p className="row-more">
          Showing {shown.length} of {rows.length} rows.
        </p>
      )}

      {constant.map(([column, value]) => (
        <p key={column} className="row-constant">
          <span>{column.replace(/_/g, " ")}:</span> {value}
        </p>
      ))}
    </div>
  );
}

/**
 * A cell's display form.
 *
 * URLs become a short link rather than wrapped text. A full article URL is
 * ninety characters of slug that no one reads, and letting it wrap turns one
 * row into a column-height block, pushing the rows either side off screen.
 * The link still carries the full address in its href and its tooltip.
 */
function renderCell(value: unknown) {
  if (typeof value === "string" && /^https?:\/\//.test(value)) {
    let host = value;
    try {
      host = new URL(value).hostname.replace(/^www\./, "");
    } catch {
      // Not parseable; fall back to showing the raw string.
    }
    return (
      <a href={value} target="_blank" rel="noopener noreferrer nofollow" title={value}>
        {host} ↗
      </a>
    );
  }
  return formatCell(value);
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (Array.isArray(value)) {
    return value
      .map((item) =>
        typeof item === "object" && item !== null ? JSON.stringify(item) : String(item),
      )
      .join(", ");
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
