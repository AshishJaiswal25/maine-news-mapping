/**
 * What has and has not been surveyed.
 *
 * Rendered on screen at all times, never in a tooltip or an About page. The
 * distinction it carries - "no outlet covers this town" versus "we have not
 * looked at this town" - is the one a fluent paragraph most easily blurs, and
 * the one with the worst consequences when it does. The API assembles the text
 * from recorded runs rather than letting the model write it, so this component
 * displays it verbatim and never paraphrases.
 */

import type { SurveyNote } from "./api/types";

const LABELS: Record<SurveyNote["completeness"], string> = {
  none: "Nothing surveyed yet",
  partial: "Partially surveyed",
  scoped: "Within a surveyed area",
};

export function SurveyBanner({ note, label }: { note: SurveyNote | null; label?: string }) {
  if (!note) {
    return (
      <div className="survey-banner survey-none">
        <span className="pill">No data yet</span>
        <span>
          Ask a question to see what has been surveyed. Nothing on this map should be read as
          evidence that coverage is absent.
        </span>
      </div>
    );
  }

  return (
    <div className={`survey-banner survey-${note.completeness}`}>
      <span className="pill">{label ?? LABELS[note.completeness]}</span>
      <span>{note.caveat}</span>
      {note.scopes_surveyed.length > 0 && (
        <span className="scopes">Surveyed: {note.scopes_surveyed.join("; ")}</span>
      )}
    </div>
  );
}
