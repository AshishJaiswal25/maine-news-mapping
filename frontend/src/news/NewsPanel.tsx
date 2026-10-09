/**
 * The news view: one window of Media Cloud stories, geotagged.
 *
 * The two views answer different questions and the toggle says which one is
 * showing in words, not just colour. "Written about" counts each distinct story
 * once at the places it is about; "Published from" counts each outlet's copy at
 * that outlet's home town. A town can be busy in one and empty in the other,
 * and that gap - written about but with no newsroom of its own, or the reverse
 * - is the point of showing both.
 *
 * Clicking a place lists the stories behind its count, with the evidence quote
 * for each tag, so a reader can check the tagging rather than trust it.
 */

import { useEffect, useMemo, useState } from "react";

import { ApiError, fetchNewsStories } from "../api/client";
import type {
  Municipality,
  NewsCoverage,
  NewsStories,
  NewsSummary,
  NewsView,
  SelectedPlace,
} from "../api/types";

interface Props {
  view: NewsView;
  onView: (view: NewsView) => void;
  includeMentioned: boolean;
  onIncludeMentioned: (value: boolean) => void;
  summary: NewsSummary | null;
  coverage: NewsCoverage | null;
  error: string | null;
  selected: SelectedPlace | null;
  onSelect: (place: SelectedPlace) => void;
  onClear: () => void;
  level: SelectedPlace["level"];
  municipalities: Municipality[];
  countyNames: Record<string, string>;
}

const BASIS_LABEL: Record<string, string> = {
  headline_only: "headline only",
  full_text_truncated: "long article, truncated",
};

function formatDate(value: string): string {
  const date = new Date(value.length <= 10 ? `${value}T12:00:00` : value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function NewsPanel({
  view,
  onView,
  includeMentioned,
  onIncludeMentioned,
  summary,
  coverage,
  error,
  selected,
  onSelect,
  onClear,
  level,
  municipalities,
  countyNames,
}: Props) {
  const [stories, setStories] = useState<NewsStories | null>(null);
  const [storiesError, setStoriesError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const topicLabels = useMemo(
    () => new Map((summary?.topics ?? []).map((topic) => [topic.id, topic])),
    [summary],
  );

  useEffect(() => {
    if (!selected) {
      setStories(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setStoriesError(null);
    fetchNewsStories(selected.geoid, view, includeMentioned)
      .then((result) => !cancelled && setStories(result))
      .catch(
        (exc) => !cancelled && setStoriesError(exc instanceof ApiError ? exc.message : String(exc)),
      )
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [selected, view, includeMentioned]);

  const names = useMemo(
    () => Object.fromEntries(municipalities.map((m) => [m.geoid, m.full_name])),
    [municipalities],
  );

  const values = level === "county" ? coverage?.county_values : coverage?.town_values;
  const top = useMemo(
    () =>
      Object.entries(values ?? {})
        .filter(([, value]) => value > 0)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 8),
    [values],
  );
  const zeroCount = Object.values(values ?? {}).filter((value) => value === 0).length;
  const counts = summary?.counts;
  const tagged = counts?.geotag_runs?.ok ?? 0;
  const textOk = counts?.text?.ok ?? 0;
  const label = (geoid: string) =>
    level === "county" ? (countyNames[geoid] ?? geoid) : (names[geoid] ?? geoid);

  return (
    <aside className="news-panel">
      <header className="chat-header">
        <h1>Maine news, last {summary?.window?.days ?? 7} days</h1>
        <p>
          {summary?.window
            ? `${formatDate(summary.window.start)} – ${formatDate(summary.window.end)} · Media Cloud`
            : "Media Cloud · Maine State & Local collection"}
        </p>
      </header>

      <div className="news-body">
        {error && <div className="bubble bubble-error">{error}</div>}

        <section className="news-section">
          <div className="segmented" role="radiogroup" aria-label="What the map counts">
            <label className={view === "about" ? "is-active" : ""}>
              <input
                type="radio"
                name="news-view"
                checked={view === "about"}
                onChange={() => onView("about")}
              />
              Written about
            </label>
            <label className={view === "published" ? "is-active" : ""}>
              <input
                type="radio"
                name="news-view"
                checked={view === "published"}
                onChange={() => onView("published")}
              />
              Published from
            </label>
          </div>
          <p className="hint">
            {view === "about"
              ? "Each distinct story, counted once at every place Claude found it is about."
              : "Each outlet's copy of a story, counted at the outlet's home town."}
          </p>
          {view === "about" && (
            <label className="news-check">
              <input
                type="checkbox"
                checked={includeMentioned}
                onChange={(event) => onIncludeMentioned(event.target.checked)}
              />
              Include places only mentioned in passing
            </label>
          )}
        </section>

        {counts && (
          <section className="news-section news-stats">
            <div>
              <strong>{counts.stories.toLocaleString()}</strong>
              <span>stories from {counts.outlets} outlets</span>
            </div>
            <div>
              <strong>{counts.groups.toLocaleString()}</strong>
              <span>distinct after merging {counts.merged_copies} copies</span>
            </div>
            <div>
              <strong>{textOk.toLocaleString()}</strong>
              <span>with full article text</span>
            </div>
            <div>
              <strong>{tagged.toLocaleString()}</strong>
              <span>
                geotagged
                {counts.groups > 0 && tagged < counts.groups ? ` of ${counts.groups}` : ""}
              </span>
            </div>
          </section>
        )}

        {selected ? (
          <section className="news-section">
            <div className="news-place-head">
              <h2>{selected.name}</h2>
              <button type="button" className="link-button" onClick={onClear}>
                Clear
              </button>
            </div>
            {loading && <p className="hint">Loading stories…</p>}
            {storiesError && <p className="hint">{storiesError}</p>}
            {stories && !loading && (
              <>
                <p className="hint">
                  {stories.total === 0
                    ? view === "about"
                      ? "No story in the indexed outlets was tagged to this place in this window."
                      : "No indexed outlet is based here."
                    : `${stories.total} ${stories.total === 1 ? "story" : "stories"}`}
                </p>
                <ul className="story-list">
                  {stories.stories.map((story) => (
                    <li key={story.group_id}>
                      <a href={story.url} target="_blank" rel="noreferrer">
                        {story.title}
                      </a>
                      <div className="story-meta">
                        {formatDate(story.published_at)} · {story.outlets.join(", ")}
                        {story.copies > 1 && ` · ${story.copies} copies`}
                        {story.role === "mentioned" && <span className="tag">mentioned</span>}
                        {story.topic && (
                          <span
                            className="tag"
                            title={[story.topic, ...story.also_topics]
                              .map((t) => topicLabels.get(t)?.label ?? t)
                              .join(" · ")}
                          >
                            {topicLabels.get(story.topic)?.short ?? story.topic}
                          </span>
                        )}
                        {story.input_basis && BASIS_LABEL[story.input_basis] && (
                          <span className="tag tag-warn">{BASIS_LABEL[story.input_basis]}</span>
                        )}
                      </div>
                      {story.evidence && <blockquote>{story.evidence}</blockquote>}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        ) : (
          <section className="news-section">
            <h3 className="news-subhead">
              Most {view === "about" ? "written about" : "published from"}
            </h3>
            {top.length === 0 ? (
              <p className="hint">Nothing to show yet.</p>
            ) : (
              <ol className="top-list">
                {top.map(([geoid, value]) => (
                  <li key={geoid}>
                    <button
                      type="button"
                      onClick={() => onSelect({ geoid, name: label(geoid), level })}
                    >
                      <span>{label(geoid)}</span>
                      <em>{value}</em>
                    </button>
                  </li>
                ))}
              </ol>
            )}
            {zeroCount > 0 && (
              <p className="hint">
                {zeroCount} {level === "county" ? "counties" : "places"}{" "}
                {view === "about" ? "had no tagged story" : "have no indexed outlet"}. Click any
                place on the map to see its stories.
              </p>
            )}
          </section>
        )}

        {summary &&
          (summary.unverified_home_towns.length > 0 || summary.uncatalogued_outlets.length > 0) && (
            <details className="provenance news-section">
              <summary>Needs review</summary>
              {summary.unverified_home_towns.length > 0 && (
                <p>
                  Home town not yet verified:{" "}
                  <code>{summary.unverified_home_towns.join(", ")}</code>
                </p>
              )}
              {summary.uncatalogued_outlets.length > 0 && (
                <p>
                  No home town recorded (absent from “published from”):{" "}
                  <code>{summary.uncatalogued_outlets.join(", ")}</code>
                </p>
              )}
              {summary.top_unresolved_places.length > 0 && (
                <p>
                  Names Claude returned that the gazetteer rejected:{" "}
                  <code>
                    {summary.top_unresolved_places.map(([name, n]) => `${name} ×${n}`).join(", ")}
                  </code>
                </p>
              )}
            </details>
          )}
      </div>
    </aside>
  );
}
