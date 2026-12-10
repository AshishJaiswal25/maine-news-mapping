/**
 * The news view: one window of Media Cloud stories, tagged to the places they are about.
 *
 * The two views answer different questions and the toggle says which one is
 * showing in words, not just colour. "Written about" counts each distinct story
 * once at the places it is about; "Published from" counts each story once, at
 * the home town of the outlet that published it first. A town can be busy in
 * one and empty in the other,
 * and that gap - written about but with no newsroom of its own, or the reverse
 * - is the point of showing both.
 *
 * Clicking a place lists the stories behind its count, with the evidence quote
 * for each tag, so a reader can check the tagging rather than trust it.
 *
 * The third view, Deserts, puts each place in a category by the rule in
 * src/news/deserts.py and states that rule beside the map, with the category
 * counts as text, so nothing on the map has to be read from colour alone.
 */

import { useEffect, useMemo, useState } from "react";

import { ApiError, fetchNewsStories, fetchNewsTrend } from "../api/client";
import type {
  DesertCategoryId,
  District,
  DistrictsResponse,
  Municipality,
  StoryBreakdownRow,
  NewsCoverage,
  NewsDeserts,
  NewsMapView,
  NewsPeriod,
  NewsStories,
  NewsSummary,
  NewsTrend,
  NewsView,
  SelectedPlace,
} from "../api/types";
import {
  DESERT_COLOURS,
  type DesertFilter,
  desertShown,
  toggleDesertCategory,
} from "../map/deserts";
import { displayNames, districtTowns } from "../map/names";
import { donutSlices } from "./donut";
import { ALL_DAYS, hasPeriod, periodLabel } from "./period";
import { TrendChart } from "./TrendChart";

interface Props {
  view: NewsMapView;
  onView: (view: NewsMapView) => void;
  includeMentioned: boolean;
  onIncludeMentioned: (value: boolean) => void;
  summary: NewsSummary | null;
  /** The days the map counts, which the place lists and counts follow. */
  period: NewsPeriod;
  coverage: NewsCoverage | null;
  deserts: NewsDeserts | null;
  desertFilter: DesertFilter;
  onDesertFilter: (filter: DesertFilter) => void;
  error: string | null;
  selected: SelectedPlace | null;
  onSelect: (place: SelectedPlace) => void;
  onClear: () => void;
  /** Opens a town's week as a newspaper front page, over the map. */
  onFrontPage: (geoid: string) => void;
  level: SelectedPlace["level"];
  municipalities: Municipality[];
  countyNames: Record<string, string>;
  districts: DistrictsResponse | null;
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
  period,
  coverage,
  deserts,
  desertFilter,
  onDesertFilter,
  error,
  selected,
  onSelect,
  onClear,
  onFrontPage,
  level,
  municipalities,
  countyNames,
  districts,
}: Props) {
  const [stories, setStories] = useState<NewsStories | null>(null);
  const [storiesError, setStoriesError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const storiesView: NewsView = view === "published" ? "published" : "about";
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
    fetchNewsStories(selected.geoid, storiesView, includeMentioned, 200, false, period)
      .then((result) => !cancelled && setStories(result))
      .catch(
        (exc) => !cancelled && setStoriesError(exc instanceof ApiError ? exc.message : String(exc)),
      )
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [selected, storiesView, includeMentioned, period]);

  // Stories a week for the selected place, or for all of Maine above the
  // most-covered list. The whole window whatever the dates, so it is not
  // fetched again when they change. The desert summary has no chart.
  const [trend, setTrend] = useState<NewsTrend | null>(null);
  const [trendLoading, setTrendLoading] = useState(false);
  const trendGeoid = selected?.geoid ?? null;
  const wantTrend = selected !== null || view !== "deserts";
  useEffect(() => {
    if (!wantTrend) return;
    let cancelled = false;
    setTrendLoading(true);
    fetchNewsTrend(trendGeoid, storiesView, includeMentioned)
      .then((result) => !cancelled && setTrend(result))
      // A server without the trend route draws no chart rather than an error.
      .catch(() => !cancelled && setTrend(null))
      .finally(() => !cancelled && setTrendLoading(false));
    return () => {
      cancelled = true;
    };
  }, [trendGeoid, storiesView, includeMentioned, wantTrend]);

  const names = useMemo(() => displayNames(municipalities), [municipalities]);

  const districtById = useMemo(
    () =>
      new Map<string, District>(
        districts
          ? [...districts.chambers.house, ...districts.chambers.senate].map((d) => [d.id, d])
          : [],
      ),
    [districts],
  );
  const values =
    level === "town"
      ? coverage?.town_values
      : level === "county"
        ? coverage?.county_values
        : coverage?.district_values?.[level];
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
  const breakdown = summary?.breakdown ?? [];
  const onMap = breakdown.find((row) => row.id === "on_map")?.stories;
  const textOk = counts?.text?.ok ?? 0;
  const label = (geoid: string) =>
    level === "town"
      ? (names[geoid] ?? geoid)
      : level === "county"
        ? (countyNames[geoid] ?? geoid)
        : (districtById.get(geoid)?.name ?? geoid);
  const selectedDistrict = selected ? districtById.get(selected.geoid) : undefined;
  const narrowed = hasPeriod(period);

  return (
    <aside className="news-panel">
      <header className="chat-header">
        <h1>Maine news, last {summary?.window?.days ?? 7} days</h1>
        <p>
          {summary?.window
            ? narrowed
              ? `Showing ${periodLabel(period, summary.window)} of ${periodLabel(ALL_DAYS, summary.window)} · Media Cloud`
              : `${formatDate(summary.window.start)} – ${formatDate(summary.window.end)} · Media Cloud`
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
            <label className={view === "deserts" ? "is-active" : ""}>
              <input
                type="radio"
                name="news-view"
                checked={view === "deserts"}
                onChange={() => onView("deserts")}
              />
              Deserts
            </label>
          </div>
          <p className="hint">
            {view === "about"
              ? "Each distinct story, counted once at every place Claude found it is about."
              : view === "published"
                ? "Each story about Maine, counted once at the home town of the outlet that published it first."
                : "Each place by how much of its news is about its local government or schools."}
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
              <strong>{(onMap ?? tagged).toLocaleString()}</strong>
              <span>about a Maine place, on the map</span>
            </div>
          </section>
        )}

        {selected ? (
          <section className="news-section">
            <div className="news-place-head">
              <h2>{selected.name}</h2>
              <div className="news-place-actions">
                {selected.level === "town" && (
                  <button
                    type="button"
                    className="front-page-button"
                    onClick={() => onFrontPage(selected.geoid)}
                    title="See this town's week as a newspaper front page"
                  >
                    Front page
                  </button>
                )}
                <button type="button" className="link-button" onClick={onClear}>
                  Clear
                </button>
              </div>
            </div>
            {selectedDistrict && (
              <p className="hint">{districtTowns(selectedDistrict, names, 12)}</p>
            )}
            {view === "deserts" && deserts && (
              <DesertDetail deserts={deserts} geoid={selected.geoid} level={level} />
            )}
            <TrendChart
              trend={trend}
              loading={trendLoading}
              period={period}
              heading={view === "published" ? "Stories published a week" : "Stories a week"}
            />
            {loading && <p className="hint">Loading stories…</p>}
            {storiesError && <p className="hint">{storiesError}</p>}
            {stories && !loading && (
              <>
                <p className="hint">
                  {stories.total === 0
                    ? view === "about"
                      ? `No story in the indexed outlets was tagged to this place ${narrowed ? "on these days" : "in this window"}.`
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
        ) : view === "deserts" ? (
          <DesertSummary
            deserts={deserts}
            countyNames={countyNames}
            filter={desertFilter}
            onFilter={onDesertFilter}
            level={level}
          />
        ) : (
          <>
            {trend && (
              <section className="news-section">
                <TrendChart
                  trend={trend}
                  loading={trendLoading}
                  period={period}
                  heading={
                    view === "published"
                      ? "Stories published a week, all of Maine"
                      : "Stories a week, all of Maine"
                  }
                />
              </section>
            )}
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
                        <span>
                          {label(geoid)}
                          {/* "House District 21" says nothing on its own; its towns say where. */}
                          {districtById.has(geoid) && (
                            <small>{districtTowns(districtById.get(geoid)!, names, 2)}</small>
                          )}
                        </span>
                        <em>{value}</em>
                      </button>
                    </li>
                  ))}
                </ol>
              )}
              {zeroCount > 0 && (
                <p className="hint">
                  {zeroCount}{" "}
                  {level === "town" ? "places" : level === "county" ? "counties" : "districts"}{" "}
                  {view === "about" ? "had no tagged story" : "have no indexed outlet"}. Click any
                  place on the map to see its stories.
                </p>
              )}
            </section>
          </>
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

        {breakdown.length > 0 && counts && (
          <StoryBreakdown rows={breakdown} total={counts.groups} />
        )}
      </div>
    </aside>
  );
}

const fmt = (value: number | null | undefined) =>
  value === null || value === undefined ? "–" : value.toLocaleString();

// The two deserts stay in view. The other kinds, the rule behind them and
// what the map measures fold away under "See more", so the stories chart
// below is in view too.
const ALWAYS_LISTED: ReadonlySet<DesertCategoryId> = new Set(["civic_desert", "news_desert"]);

/**
 * The rule, the headline and every category, as text beside the map, each
 * category with a switch that shows only the kinds switched on.
 */
function DesertSummary({
  deserts,
  countyNames,
  filter,
  onFilter,
  level,
}: {
  deserts: NewsDeserts | null;
  countyNames: Record<string, string>;
  filter: DesertFilter;
  onFilter: (filter: DesertFilter) => void;
  level: SelectedPlace["level"];
}) {
  const [more, setMore] = useState(false);
  if (!deserts) return <p className="hint news-section">Loading the desert map…</p>;
  const { headline, rule } = deserts;
  // A kind that is switched on stays listed when the rest fold, so its switch
  // can always be turned off again.
  const listed = deserts.categories.filter(
    (category) => more || ALWAYS_LISTED.has(category.id) || (filter?.has(category.id) ?? false),
  );
  const folded = deserts.categories.length - listed.length;
  const minimum = rule.covered_minimum;
  // Counties and districts are shaded by their share of residents in deserts,
  // which no one category decides, so the switches work on the town map only.
  const countyLevel = level !== "town";
  return (
    <section className="news-section desert-summary">
      {headline.desert_population !== null && (
        <p className="desert-headline">
          <strong>{fmt(headline.desert_population)}</strong> Mainers live in places with no story
          about their local government or schools in this window
          {headline.share !== null && ` (${headline.share}% of residents of towns and cities)`}.
        </p>
      )}
      <ul className="desert-list">
        <li className="desert-all">
          <span className="desert-name">
            <strong>All</strong>
            <small>
              {countyLevel
                ? "Switch the map to Towns to show one kind of place at a time."
                : "Every kind of place. Switch one on below to see only that kind."}
            </small>
          </span>
          <label className={`switch${countyLevel ? " is-disabled" : ""}`}>
            <input
              type="checkbox"
              checked={filter === null}
              disabled={countyLevel}
              aria-label="Show every kind of place"
              onChange={(event) => onFilter(event.target.checked ? null : new Set())}
            />
            <span className="track" />
          </label>
        </li>
        {listed.map((category) => (
          <li
            key={category.id}
            className={[
              category.on_scale ? "" : "is-off-scale",
              countyLevel || desertShown(filter, category.id) ? "" : "is-faded",
            ]
              .filter(Boolean)
              .join(" ")}
          >
            <span
              className={`swatch${category.id === "cant_tell" ? " swatch-hatched" : ""}`}
              style={{ background: DESERT_COLOURS[category.id] }}
            />
            <span className="desert-name">
              <strong>{category.label}</strong>
              <small>{category.description}</small>
            </span>
            <span className="desert-count">
              {category.places}
              {category.population !== null && <small>{fmt(category.population)} people</small>}
            </span>
            <label className={`switch${countyLevel ? " is-disabled" : ""}`}>
              <input
                type="checkbox"
                checked={filter !== null && filter.has(category.id)}
                disabled={countyLevel}
                aria-label={`Show ${category.label}`}
                onChange={(event) =>
                  onFilter(toggleDesertCategory(filter, category.id, event.target.checked))
                }
              />
              <span className="track" />
            </label>
          </li>
        ))}
      </ul>
      {(more || folded > 0) && (
        <button
          type="button"
          className={`link-button desert-more${more ? " is-open" : ""}`}
          aria-expanded={more}
          onClick={() => setMore(!more)}
        >
          {more ? "See less" : `See more: ${folded} other kinds of place, and how this is measured`}
        </button>
      )}
      {more && (
        <p className="hint">
          Covered means at least {minimum} {minimum === 1 ? "story" : "stories"} mainly about the
          place's local government or schools in the window, about one a month.
          {deserts.blind_counties.length > 0 &&
            ` Can't tell: no outlet based in ${deserts.blind_counties
              .map((geoid) => `${countyNames[geoid] ?? geoid} County`)
              .join(", ")} is in Media Cloud's index, and neither are some towns' own papers.`}
        </p>
      )}
      {more && <p className="hint">{deserts.caveat}</p>}
      {more && deserts.population_source && (
        <p className="hint">Population: {deserts.population_source}.</p>
      )}
    </section>
  );
}

/** One place's category and the counts that decided it. */
function DesertDetail({
  deserts,
  geoid,
  level,
}: {
  deserts: NewsDeserts;
  geoid: string;
  level: SelectedPlace["level"];
}) {
  if (level === "house" || level === "senate") {
    const share = deserts.district_values?.[level]?.[geoid];
    return (
      <p className="desert-detail">
        {share === undefined
          ? "Can't tell: none of this district's towns can be judged from Media Cloud's index."
          : `${share}% of this district's residents live in a civic or news desert.`}
      </p>
    );
  }
  if (level === "county") {
    const share = deserts.county_values[geoid];
    return (
      <p className="desert-detail">
        {share === undefined
          ? "Can't tell: no outlet based in this county is in Media Cloud's index."
          : `${share}% of residents of this county's towns live in a civic or news desert.`}
      </p>
    );
  }
  const place = deserts.places[geoid];
  const category = deserts.categories.find((c) => c.id === place?.category);
  if (!place || !category) return null;
  return (
    <div className="desert-detail">
      <p>
        <span
          className={`swatch${category.id === "cant_tell" ? " swatch-hatched" : ""}`}
          style={{ background: DESERT_COLOURS[category.id] }}
        />
        <strong>{category.label}</strong>: {category.description.toLowerCase()}.
      </p>
      <p className="hint">
        {place.stories} {place.stories === 1 ? "story" : "stories"} mainly about it, {place.civic}{" "}
        about its government or schools
        {place.population !== null && ` · ${fmt(place.population)} residents`}.
        {place.blind === "paper" && " Its own local paper is not in Media Cloud's index."}
        {place.blind === "county" && " No outlet based in its county is in Media Cloud's index."}
      </p>
    </div>
  );
}

/**
 * The map's blues for the stories that can be mapped, greys for those that
 * cannot: the point of the chart is how much of the window is on the map.
 * Validated as a set; the legend carries every count as text.
 */
const BREAKDOWN_COLOURS: Record<StoryBreakdownRow["id"], string> = {
  on_map: "#1c5cab",
  mentioned: "#6da7ec",
  no_place: "#5f6775",
  national: "#838c9a",
  outside: "#a7afbb",
  untagged: "#d5d9df",
};

/** Every story in the window, by what it is about, as a donut and its legend. */
function StoryBreakdown({ rows, total }: { rows: StoryBreakdownRow[]; total: number }) {
  const [active, setActive] = useState<StoryBreakdownRow["id"] | null>(null);
  const slices = donutSlices(
    rows.map((row) => ({ id: row.id, value: row.stories })),
    { cx: 70, cy: 70, outer: 64, inner: 43 },
  );
  const byId = new Map(rows.map((row) => [row.id, row]));
  const focus = byId.get(active ?? "on_map") ?? rows[0];
  const pct = (n: number) => `${total ? Math.round((100 * n) / total) : 0}%`;

  return (
    <section className="news-section story-breakdown">
      <h3 className="news-subhead">What the {total.toLocaleString()} stories are about</h3>
      <div className="breakdown-body">
        <svg
          viewBox="0 0 140 140"
          role="img"
          aria-label={rows.map((row) => `${row.label}: ${row.stories}`).join("; ")}
        >
          {slices.map((slice) => {
            const row = byId.get(slice.id as StoryBreakdownRow["id"])!;
            return (
              <path
                key={slice.id}
                d={slice.path}
                fill={BREAKDOWN_COLOURS[row.id]}
                opacity={active && active !== row.id ? 0.35 : 1}
                onMouseEnter={() => setActive(row.id)}
                onMouseLeave={() => setActive(null)}
              >
                <title>{`${row.label}: ${row.stories.toLocaleString()} (${pct(row.stories)})`}</title>
              </path>
            );
          })}
          <text x="70" y="68" textAnchor="middle" className="breakdown-value">
            {focus.stories.toLocaleString()}
          </text>
          <text x="70" y="85" textAnchor="middle" className="breakdown-caption">
            {active ? pct(focus.stories) : "on the map"}
          </text>
        </svg>
        <ul className="breakdown-legend">
          {rows.map((row) => (
            <li
              key={row.id}
              className={active === row.id ? "is-active" : ""}
              onMouseEnter={() => setActive(row.id)}
              onMouseLeave={() => setActive(null)}
            >
              <i style={{ background: BREAKDOWN_COLOURS[row.id] }} />
              <span>
                {row.label}
                <small>{row.note}</small>
              </span>
              <em>
                {row.stories.toLocaleString()}
                <small>{pct(row.stories)}</small>
              </em>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
