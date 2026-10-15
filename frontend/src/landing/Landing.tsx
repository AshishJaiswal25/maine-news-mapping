/**
 * The front page: what this is, what the current window holds, and the ways in.
 *
 * It sits over the app rather than replacing it, so the map and the window's data
 * load underneath while the page is read, and "Explore the map" opens instantly.
 * Every figure comes from the same summary and coverage the app already
 * fetched; nothing here is typed in by hand except the example story.
 *
 * The hero draws all of Maine's county subdivisions as dots at their own
 * coordinates, so the state's outline appears from the data itself, shaded on
 * the map's ramp by how many stories were about each place.
 */

import { useMemo, useState } from "react";

import type { Municipality, NewsCoverage, NewsSummary } from "../api/types";
import { displayNames } from "../map/names";
import { RAMP, COLOURS } from "../map/stateColouring";
import "./landing.css";

export type EntryTarget = "news" | "network" | "ask";

/** Questions the Ask tab answers well from the window's stories. */
export const EXAMPLE_QUESTIONS = [
  "What was the news in Machias?",
  "Which towns had no story?",
  "Where did school news happen?",
  "What does the Bangor Daily News mostly cover?",
];

interface Props {
  summary: NewsSummary | null;
  coverage: NewsCoverage | null;
  municipalities: Municipality[];
  onEnter: (target: EntryTarget, question?: string) => void;
}

const WIDTH = 360;
const HEIGHT = 440;
const PAD = 14;

function formatDay(value: string): string {
  const date = new Date(`${value}T12:00:00`);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function colourFor(value: number, breaks: number[]): string {
  if (value <= 0) return COLOURS.quietZero;
  const slot = breaks.findIndex((upper) => value <= upper);
  return RAMP[Math.min(slot === -1 ? RAMP.length - 1 : slot, RAMP.length - 1)];
}

function DotMap({
  municipalities,
  coverage,
  range,
}: {
  municipalities: Municipality[];
  coverage: NewsCoverage | null;
  range: string;
}) {
  const [hover, setHover] = useState<{ name: string; value: number; x: number; y: number } | null>(
    null,
  );

  const dots = useMemo(() => {
    if (municipalities.length === 0) return [];
    const names = displayNames(municipalities);
    const lats = municipalities.map((m) => m.latitude);
    const lons = municipalities.map((m) => m.longitude);
    const [minLat, maxLat] = [Math.min(...lats), Math.max(...lats)];
    const [minLon, maxLon] = [Math.min(...lons), Math.max(...lons)];
    // Equirectangular with the mid-latitude correction: at Maine's latitude a
    // degree of longitude is about 70% of a degree of latitude.
    const k = Math.cos((((minLat + maxLat) / 2) * Math.PI) / 180);
    const spanX = (maxLon - minLon) * k;
    const spanY = maxLat - minLat;
    const scale = Math.min((WIDTH - 2 * PAD) / spanX, (HEIGHT - 2 * PAD) / spanY);
    const offsetX = (WIDTH - spanX * scale) / 2;
    const offsetY = (HEIGHT - spanY * scale) / 2;
    const values = coverage?.town_values ?? {};
    return municipalities
      .map((m) => ({
        geoid: m.geoid,
        name: names[m.geoid] ?? m.full_name,
        value: values[m.geoid] ?? 0,
        x: offsetX + (m.longitude - minLon) * k * scale,
        y: offsetY + (maxLat - m.latitude) * scale,
      }))
      .sort((a, b) => a.value - b.value); // busiest drawn last, on top
  }, [municipalities, coverage]);

  const breaks = coverage?.breaks ?? [];
  const labelled = useMemo(() => [...dots].sort((a, b) => b.value - a.value).slice(0, 3), [dots]);

  return (
    <figure className="landing-dots">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label="Every Maine town, plantation and township as a dot at its location, shaded by how many stories were mainly about it."
        onMouseLeave={() => setHover(null)}
      >
        {dots.map((dot) => (
          <circle
            key={dot.geoid}
            cx={dot.x}
            cy={dot.y}
            r={dot.value > 0 ? 3.6 : 2.6}
            fill={colourFor(dot.value, breaks)}
            stroke={dot.value > 0 ? "#ffffff" : COLOURS.quietOutline}
            strokeWidth={dot.value > 0 ? 0.8 : 0.7}
            onMouseEnter={() => setHover(dot)}
          />
        ))}
        {labelled.map((dot) => (
          <text key={dot.geoid} x={dot.x + 7} y={dot.y + 4} className="landing-dot-label">
            {dot.name.replace(/ (city|town)$/, "")}
          </text>
        ))}
      </svg>
      {hover && (
        <div
          className="landing-dot-tip"
          style={{ left: `${(hover.x / WIDTH) * 100}%`, top: `${(hover.y / HEIGHT) * 100}%` }}
        >
          <strong>{hover.name}</strong>
          <span>
            {hover.value === 0
              ? "no story"
              : `${hover.value} ${hover.value === 1 ? "story" : "stories"}`}
          </span>
        </div>
      )}
      <figcaption>
        Each dot is one of Maine's {municipalities.length || 529} towns, plantations and townships,
        shaded by the stories mainly about it, {range}.
      </figcaption>
    </figure>
  );
}

export function Landing({ summary, coverage, municipalities, onEnter }: Props) {
  const week = summary?.window;
  const places = municipalities.length || 529;
  const covered = coverage
    ? Object.values(coverage.town_values).filter((value) => value > 0).length
    : null;
  const range = week ? `${formatDay(week.start)} to ${formatDay(week.end)}` : "the current window";

  const stats = [
    { value: summary?.counts.groups, label: "distinct stories" },
    { value: summary?.counts.outlets, label: "Maine outlets" },
    { value: covered, label: `of ${places} places had a story` },
    { value: summary?.counts.stories, label: "outlet copies merged into those stories" },
  ];

  return (
    <div className="landing" role="main">
      <div className="landing-inner">
        <header className="landing-hero">
          <div className="landing-copy">
            <p className="landing-eyebrow">Maine News Ecosystem Map · {range}</p>
            <h1>Where Maine's local news lands, town by town</h1>
            <p className="landing-lede">
              Every story Maine's newsrooms published from {range}, read by Claude and placed on a
              map of all {places} Maine towns, plantations and townships, with its topic. See which
              places get covered, which outlets cover them, and ask questions in plain English.
            </p>
            <div className="landing-actions">
              <button type="button" className="landing-primary" onClick={() => onEnter("news")}>
                Explore the map
              </button>
              <button type="button" className="landing-secondary" onClick={() => onEnter("ask")}>
                Ask a question
              </button>
              <button type="button" className="landing-link" onClick={() => onEnter("network")}>
                See the coverage network →
              </button>
            </div>
            <dl className="landing-stats">
              {stats.map((stat) => (
                <div key={stat.label}>
                  <dt>{stat.label}</dt>
                  <dd>{stat.value != null ? stat.value.toLocaleString() : "…"}</dd>
                </div>
              ))}
            </dl>
          </div>
          <DotMap municipalities={municipalities} coverage={coverage} range={range} />
        </header>

        <section className="landing-section">
          <h2>Three ways in</h2>
          <div className="landing-cards">
            <article>
              <h3>News map</h3>
              <p>
                How many stories each town and county got. Click a town for its stories, with the
                line from each article that places it there.
              </p>
              <button type="button" onClick={() => onEnter("news")}>
                Open the map
              </button>
            </article>
            <article>
              <h3>Network</h3>
              <p>
                Which outlets cover which places, where coverage flows from, and a topics view of
                what each newsroom mostly writes about.
              </p>
              <button type="button" onClick={() => onEnter("network")}>
                Open the network
              </button>
            </article>
            <article>
              <h3>Ask</h3>
              <p>
                Questions in plain English, answered from the same stories, with the table behind
                each answer and a map when there is one to draw.
              </p>
              <button type="button" onClick={() => onEnter("ask")}>
                Ask a question
              </button>
            </article>
          </div>
        </section>

        <section className="landing-section landing-try">
          <h2>Try asking</h2>
          <div className="landing-questions">
            {EXAMPLE_QUESTIONS.map((question) => (
              <button key={question} type="button" onClick={() => onEnter("ask", question)}>
                {question}
              </button>
            ))}
          </div>
        </section>

        <section className="landing-section">
          <h2>What Claude does with each story</h2>
          <div className="landing-example">
            <div>
              <p className="landing-example-meta">machiasnews.com · Oct 1, 2026</p>
              <p className="landing-example-title">
                Machias Officials Considering Ways to Reduce Deer Presence Downtown
              </p>
            </div>
            <dl>
              <div>
                <dt>Place</dt>
                <dd>Machias, Washington County · main subject</dd>
              </div>
              <div>
                <dt>Topic</dt>
                <dd>Local government and elections · also Environment</dd>
              </div>
              <div>
                <dt>Scope</dt>
                <dd>Local</dd>
              </div>
            </dl>
          </div>
          <ol className="landing-steps">
            <li>
              <strong>Collect</strong>
              <span>Stories from Media Cloud's Maine collection, {range}.</span>
            </li>
            <li>
              <strong>Read</strong>
              <span>Article text is fetched from each link, respecting robots.txt.</span>
            </li>
            <li>
              <strong>Merge</strong>
              <span>Copies of the same story across outlets become one story.</span>
            </li>
            <li>
              <strong>Tag</strong>
              <span>Claude names the places, topic and scope, quoting its evidence.</span>
            </li>
            <li>
              <strong>Check</strong>
              <span>Every place is matched against the Census list of Maine towns.</span>
            </li>
          </ol>
        </section>

        <footer className="landing-footer">
          <p>
            Counts cover the outlets in Media Cloud's index for {range}. Many small weeklies are not
            in that index, so a town without a story here may still have local news.
          </p>
          <button type="button" className="landing-primary" onClick={() => onEnter("news")}>
            Explore the map
          </button>
        </footer>
      </div>
    </div>
  );
}
