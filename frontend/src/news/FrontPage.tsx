/**
 * A town's week laid out as a newspaper front page: a full-page sheet over the
 * map, in the same browser tab.
 *
 * Opened from the town panel's "Front page" button or a `?paper=` link, and
 * closed by its Close button, Esc, a click on the dimmed map around it, or the
 * browser's Back button, which all return to the map as it was. The rules
 * (which week, which lead, which sections) live in paper.ts; this draws them,
 * in three columns on a wide screen and one on a phone. A desert town gets an
 * empty page that says so, a town the map can't judge gets a note about the
 * data instead, and every headline links to its outlet. No article text
 * appears: only headlines, outlets and dates.
 */

import {
  type CSSProperties,
  type ReactNode,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { ApiError, fetchNewsStories } from "../api/client";
import type { DesertCategoryId, NewsDeserts, NewsStories, NewsStory, NewsSummary } from "../api/types";
import { DESERT_COLOURS } from "../map/deserts";
import { buildFrontPage, openingWeek, type PaperWeek, paperWeeks } from "./paper";
import "./frontPage.css";

/** Loaded the first time a front page shows, so the map never waits on it. */
const NEWSPAPER_TYPE =
  "https://fonts.googleapis.com/css2?family=Libre+Franklin:wght@400;500;600;700" +
  "&family=Newsreader:opsz,wght@6..72,400;6..72,600;6..72,700&family=UnifrakturMaguntia&display=swap";

const DEFAULT_CIVIC_TOPICS: readonly string[] = ["government", "education"];
const SHOWN_PER_SECTION = 3;
/** Categories whose missing civic sections are the point of the page. */
const CIVIC_GAP_CATEGORIES: ReadonlySet<DesertCategoryId> = new Set(["civic_desert", "news_desert"]);

interface Props {
  geoid: string;
  name: string;
  /** A day in the week to open on; null opens the latest full week. */
  day: string | null;
  countyNames: Record<string, string>;
  summary: NewsSummary | null;
  deserts: NewsDeserts | null;
  /** Told the first day of each week the reader turns to. */
  onWeek: (start: string) => void;
  onClose: () => void;
}

function useNewspaperType() {
  useEffect(() => {
    if (document.querySelector("link[data-newspaper-type]")) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = NEWSPAPER_TYPE;
    link.dataset.newspaperType = "";
    document.head.appendChild(link);
  }, []);
}

function onDay(iso: string, options: Intl.DateTimeFormatOptions): string {
  const [year, month, date] = iso.slice(0, 10).split("-").map(Number);
  const value = new Date(Date.UTC(year, month - 1, date));
  return Number.isNaN(value.getTime())
    ? iso
    : value.toLocaleDateString(undefined, { timeZone: "UTC", ...options });
}
const monthDay = (iso: string) => onDay(iso, { month: "short", day: "numeric" });
const shortDay = (iso: string) => onDay(iso, { weekday: "short", month: "short", day: "numeric" });

function weekRange(week: PaperWeek): string {
  const year = week.end.slice(0, 4);
  return week.start === week.end
    ? `${monthDay(week.start)}, ${year}`
    : `${monthDay(week.start)} – ${monthDay(week.end)}, ${year}`;
}

const count = (n: number, one: string, many: string) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

function Byline({ story }: { story: NewsStory }) {
  return (
    <span className="fp-byline">
      {story.outlets.map((outlet, i) => (
        <span key={outlet}>
          {i > 0 && " and "}
          <span className="fp-outlet">{outlet}</span>
        </span>
      ))}
      {` · ${shortDay(story.published_at)}`}
    </span>
  );
}

function Headline({ story }: { story: NewsStory }) {
  return (
    <a className="fp-hed" href={story.url} target="_blank" rel="noreferrer">
      {story.title}
    </a>
  );
}

function StoryList({ stories }: { stories: NewsStory[] }) {
  return (
    <ul className="fp-stories">
      {stories.map((story) => (
        <li key={story.group_id}>
          <Headline story={story} />
          <Byline story={story} />
        </li>
      ))}
    </ul>
  );
}

/** What the index misses, as the empty page's headline says it. */
function blindHeadline(name: string, blind: "county" | "paper" | null): string {
  if (blind === "paper") return `We can't see ${name}'s own paper.`;
  if (blind === "county") return `We can't see the newsrooms near ${name}.`;
  return `We can't see ${name}'s local news.`;
}

function blindReason(blind: "county" | "paper" | null): string {
  if (blind === "paper") return "Its own local paper is not in Media Cloud's index";
  if (blind === "county") return "No outlet based in its county is in Media Cloud's index";
  return "Media Cloud's index cannot see its local outlets";
}

export function FrontPage({
  geoid,
  name,
  day,
  countyNames,
  summary,
  deserts,
  onWeek,
  onClose,
}: Props) {
  useNewspaperType();

  // Esc closes. Focus starts on Close and goes back where it was; the map
  // behind stays still while the page scrolls.
  const close = useRef(onClose);
  close.current = onClose;
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButton.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close.current();
    };
    document.addEventListener("keydown", onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      before?.focus();
    };
  }, []);

  const newsWindow = summary?.window ?? null;
  const weeks = useMemo(() => (newsWindow ? paperWeeks(newsWindow) : []), [newsWindow]);
  const [weekIndex, setWeekIndex] = useState<number | null>(null);
  useEffect(() => {
    if (weeks.length > 0 && weekIndex === null) setWeekIndex(openingWeek(weeks, day));
  }, [weeks, weekIndex, day]);
  const week = weekIndex === null ? null : weeks[weekIndex];

  const [stories, setStories] = useState<NewsStories | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!week) return;
    let live = true;
    setStories(null);
    setError(null);
    fetchNewsStories(geoid, "about", true, 1000, false, { start: week.start, end: week.end })
      .then((response) => live && setStories(response))
      .catch((exc) => live && setError(exc instanceof ApiError ? exc.message : String(exc)));
    return () => {
      live = false;
    };
  }, [geoid, week]);

  function turn(step: number) {
    if (weekIndex === null) return;
    const target = Math.min(weeks.length - 1, Math.max(0, weekIndex + step));
    if (target === weekIndex) return;
    setWeekIndex(target);
    onWeek(weeks[target].start);
  }

  const town = name || "This town";
  const county = countyNames[geoid.slice(0, 5)] ?? null;
  const place = deserts?.places[geoid] ?? null;
  const category = deserts?.categories.find((c) => c.id === place?.category) ?? null;
  const colour = category ? DESERT_COLOURS[category.id] : "var(--fp-rule)";
  const civicTopics = deserts?.rule.civic_topics ?? DEFAULT_CIVIC_TOPICS;
  const page = useMemo(
    () => (stories ? buildFrontPage(stories.stories, summary?.topics ?? [], civicTopics) : null),
    [stories, summary, civicTopics],
  );
  const since = newsWindow ? monthDay(newsWindow.start) : "";
  const showGaps = category !== null && CIVIC_GAP_CATEGORIES.has(category.id);
  const range = week ? weekRange(week) : "";
  const isLatest = weekIndex !== null && weekIndex === weeks.length - 1;

  let verdict: string | null = null;
  if (place && category) {
    if (category.id === "civic_desert") {
      verdict = `${town} is a civic desert: ${count(place.stories, "story", "stories")} since ${since}, none about its local government or schools.`;
    } else if (category.id === "thin") {
      verdict = `${town} has thin civic coverage: ${count(place.civic, "story", "stories")} about its local government or schools since ${since}, less than one a month.`;
    } else if (category.id === "cant_tell" && !(page && page.main.length === 0)) {
      // An empty week says this in its own box instead.
      verdict = `The map can't tell whether ${town} has local civic news. ${blindReason(place.blind)}, so a gap here may be a gap in the data.`;
    } else if (!category.on_scale) {
      verdict = `${category.label}: ${category.description}.`;
    }
  }

  let body: ReactNode;
  if (error) {
    body = <p className="fp-status">{error}</p>;
  } else if (!page || !week) {
    body = <p className="fp-status">Setting the page…</p>;
  } else if (page.main.length === 0) {
    const cantTell = category?.id === "cant_tell";
    body = (
      <div className="fp-blank-page">
        <div className="fp-blank-cols" aria-hidden="true">
          {[true, false, true].map((short, i) => (
            <div key={i} className="fp-blank-col">
              <span className="fp-bar" />
              <span className={`fp-bar${short ? " fp-bar-short" : ""}`} />
              <span className="fp-lines" />
            </div>
          ))}
        </div>
        <div className="fp-notice">
          {category && <span className="fp-chip">{category.label}</span>}
          <h3>
            {cantTell
              ? blindHeadline(town, place?.blind ?? null)
              : `Nothing was reported about ${town} this week.`}
          </h3>
          <p>
            {cantTell
              ? `${blindReason(place?.blind ?? null)}, so an empty week here says nothing about local reporting.`
              : place && place.stories > 0
                ? `${count(place.stories, "story", "stories")} since ${since} had ${town} as their main subject, none of them this week.`
                : `No story since ${since} had ${town} as its main subject.`}
          </p>
        </div>
      </div>
    );
  } else {
    body = (
      <>
        {page.lead && (
          <section className="fp-lead">
            <span className="fp-kicker">
              {page.index.find((entry) => entry.id === (page.lead?.topic ?? "other"))?.label ?? "Other"}
            </span>
            <Headline story={page.lead} />
            <Byline story={page.lead} />
          </section>
        )}
        <div className="fp-columns">
          {page.sections.map((section) => {
            if (section.total === 0) {
              const what =
                section.id === "government"
                  ? "local government"
                  : section.id === "education"
                    ? "schools"
                    : section.label.toLowerCase();
              return (
                <section key={section.id} className={`fp-dept${showGaps ? " fp-civic-gap" : ""}`}>
                  <h4 className="fp-dept-head">{section.label}</h4>
                  <div className="fp-blank-block">
                    <p>No reporting on {what} this week.</p>
                  </div>
                </section>
              );
            }
            const shown = section.stories.slice(0, SHOWN_PER_SECTION);
            const rest = section.stories.slice(SHOWN_PER_SECTION);
            return (
              <section key={section.id} className="fp-dept">
                <h4 className="fp-dept-head">
                  {section.label}
                  <span className="fp-count">{section.total}</span>
                </h4>
                <StoryList stories={shown} />
                {rest.length > 0 && (
                  <details className="fp-more">
                    <summary>
                      {rest.length} more in {section.label}
                    </summary>
                    <StoryList stories={rest} />
                  </details>
                )}
              </section>
            );
          })}
        </div>
      </>
    );
  }

  return (
    <div
      className="fp-overlay"
      // A click on the dimmed map around the sheet closes it, like Close.
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="fp-sheet"
        role="dialog"
        aria-modal="true"
        aria-label={`${town} front page${range ? `, ${range}` : ""}`}
      >
        <div className="fp-bar-top">
          <div className="fp-weeks" role="group" aria-label="Week shown">
            <button
              type="button"
              onClick={() => turn(-1)}
              disabled={!weekIndex}
              aria-label="Earlier week"
            >
              ‹<span className="fp-wordy"> Earlier week</span>
            </button>
            <span className="fp-week-label">
              {range}
              {week?.partial && isLatest ? " · so far" : ""}
            </span>
            <button
              type="button"
              onClick={() => turn(1)}
              disabled={weekIndex === null || isLatest}
              aria-label="Later week"
            >
              <span className="fp-wordy">Later week </span>›
            </button>
          </div>
          <button type="button" className="fp-close" ref={closeButton} onClick={onClose}>
            Close <span aria-hidden="true">✕</span>
          </button>
        </div>

        <div className="fp-block">
          <article
            className="fp-paper"
            style={{ "--fp-chip": colour } as CSSProperties}
            aria-label={`${town} front page${range ? `, ${range}` : ""}`}
          >
            <div className="fp-folio">
              <span>{range ? `Week of ${range}` : " "}</span>
              <span>Maine News Map</span>
            </div>
            <header className="fp-masthead">
              <div className="fp-ear fp-ear-left">
                {county && <span className="fp-ear-label">{county} County</span>}
                {place?.population != null && <span>Population {place.population.toLocaleString()}</span>}
              </div>
              <h3 className="fp-mast-name">{town}</h3>
              <div className="fp-ear fp-ear-right">
                {category && <span className="fp-chip">{category.label}</span>}
                {place && (
                  <span>
                    {place.stories > 0
                      ? `${count(place.civic, "civic story", "civic stories")} since ${since}`
                      : `No stories since ${since}`}
                  </span>
                )}
              </div>
            </header>
            <div className="fp-dateline">
              <span className="fp-where">{town}, Maine</span>
              {page && (
                <span>
                  {page.main.length > 0
                    ? `${count(page.main.length, "story", "stories")} this week from ${count(page.newsrooms, "newsroom", "newsrooms")}`
                    : "No stories this week"}
                </span>
              )}
            </div>
            {page && (
              <ul className="fp-index" aria-label="Sections this week">
                <li className="fp-index-heading">Inside</li>
                {page.index.map((entry) => (
                  <li
                    key={entry.id}
                    className={
                      entry.count > 0 ? undefined : entry.civic && showGaps ? "fp-none fp-gap" : "fp-none"
                    }
                  >
                    <b>{entry.label}</b>
                    <span>{entry.count > 0 ? entry.count : "—"}</span>
                  </li>
                ))}
              </ul>
            )}
            {verdict && <p className="fp-verdict">{verdict}</p>}
            {body}
            <footer className="fp-foot">
              {page && page.mentioned.length > 0 && (
                <details className="fp-mentions">
                  <summary>
                    {count(page.mentioned.length, "more story", "more stories")} mentioned {town} in passing
                  </summary>
                  <StoryList stories={page.mentioned} />
                </details>
              )}
              <p>
                Stories Claude tagged with {town} as their main subject{range ? `, ${range}` : ""}. Each
                headline links to the original story at its outlet; no article text appears here.
              </p>
            </footer>
          </article>
        </div>
      </div>
    </div>
  );
}
