/**
 * Layout and the shared state: which mode the left panel is in, and what the
 * map is showing.
 *
 * The map is persistent rather than per-message. It is the product; the panel
 * on the left is how you steer it. Two modes steer it:
 *
 * - **News** draws the recent Media Cloud window, geotagged, in one of two
 *   views. It is the default because it needs no question to be useful.
 * - **Ask** is the conversation over the outlet registry. Each answer that has
 *   something to draw can be restored from its message, so scrolling back
 *   through a session does not mean re-asking.
 *
 * Switching modes swaps the renderer, never the layers, so it is instant.
 */

import { useEffect, useMemo, useState } from "react";

import {
  ApiError,
  fetchCounties,
  fetchMunicipalities,
  fetchNewsCoverage,
  fetchNewsSummary,
} from "./api/client";
import type {
  MapSpec,
  Municipality,
  NewsCoverage,
  NewsSummary,
  NewsView,
  SelectedPlace,
  SurveyNote,
} from "./api/types";
import { ChatPanel } from "./chat/ChatPanel";
import type { Turn } from "./chat/Message";
import { MapPanel } from "./map/MapPanel";
import { hasMapContent } from "./map/applySpec";
import { NetworkView } from "./network/NetworkView";
import { NewsPanel } from "./news/NewsPanel";
import { SurveyBanner } from "./SurveyBanner";

type Mode = "news" | "ask";
type Workspace = "map" | "network";

const TABS: { id: Mode | "network"; label: string }[] = [
  { id: "news", label: "News map" },
  { id: "network", label: "Network" },
  { id: "ask", label: "Ask" },
];

/** A news coverage response as the MapSpec the renderer already understands. */
function newsSpec(coverage: NewsCoverage): MapSpec {
  const title = coverage.view === "about" ? "Stories written about" : "Stories published from";
  return {
    status: "ready",
    kind: "choropleth",
    reason: null,
    title,
    basemap: "",
    extent: "maine",
    layer: {
      mode: "value_join",
      feature_service_url: null,
      definition_expression: null,
      join_key: "geoid",
      values: coverage.town_values,
      county_values: coverage.county_values,
      geojson: null,
    },
    renderer: {
      type: "class_breaks",
      field: null,
      breaks: coverage.breaks,
      county_breaks: coverage.county_breaks,
      // Most towns have no story in a given week; that is ordinary, not alarming.
      zero_style: "quiet",
      ramp: "sequential",
    },
    legend: {
      title,
      show: true,
      zero_label:
        coverage.view === "about"
          ? "no tagged stories (indexed outlets)"
          : "no indexed outlet here",
      complete: true,
    },
    popup: { title_field: null, fields: [] },
    label_field: null,
    value_field: null,
    caption: null,
  };
}

function newsNote(coverage: NewsCoverage): SurveyNote {
  return {
    completeness: "scoped",
    scopes_surveyed: [],
    last_surveyed_at: null,
    outlets_in_registry: 0,
    pending_review: 0,
    caveat: coverage.caveat,
  };
}

export default function App() {
  const [mode, setMode] = useState<Mode>("news");
  // The network replaces the whole layout rather than the map's contents, so
  // the map itself is never touched: it stays mounted, hidden, and comes back
  // exactly as it was left.
  // `?tab=network` opens straight onto the network, so a view can be linked.
  const startOnNetwork = new URLSearchParams(window.location.search).get("tab") === "network";
  const [workspace, setWorkspace] = useState<Workspace>(startOnNetwork ? "network" : "map");
  const [networkOpened, setNetworkOpened] = useState(startOnNetwork);

  // Ask mode.
  const [turns, setTurns] = useState<Turn[]>([]);
  const [activeTurn, setActiveTurn] = useState<Turn | null>(null);

  // News mode.
  const [view, setView] = useState<NewsView>("about");
  const [includeMentioned, setIncludeMentioned] = useState(false);
  const [coverage, setCoverage] = useState<NewsCoverage | null>(null);
  const [summary, setSummary] = useState<NewsSummary | null>(null);
  const [newsError, setNewsError] = useState<string | null>(null);
  const [selected, setSelected] = useState<SelectedPlace | null>(null);
  const [level, setLevel] = useState<SelectedPlace["level"]>("town");
  const [municipalities, setMunicipalities] = useState<Municipality[]>([]);
  const [countyNames, setCountyNames] = useState<Record<string, string>>({});

  useEffect(() => {
    fetchNewsSummary()
      .then(setSummary)
      .catch((exc) => setNewsError(exc instanceof ApiError ? exc.message : String(exc)));
    fetchCounties()
      .then(({ counties }) =>
        setCountyNames(Object.fromEntries(counties.map((c) => [c.geoid, c.full_name]))),
      )
      .catch(() => undefined);
    // Loaded here rather than taken from the map, so the panel can name places
    // even when the map is slow to draw or cannot (no WebGL).
    fetchMunicipalities()
      .then((response) => setMunicipalities(response.municipalities))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchNewsCoverage(view, includeMentioned)
      .then((result) => {
        if (!cancelled) {
          setCoverage(result);
          setNewsError(null);
        }
      })
      .catch(
        (exc) => !cancelled && setNewsError(exc instanceof ApiError ? exc.message : String(exc)),
      );
    return () => {
      cancelled = true;
    };
  }, [view, includeMentioned]);

  // A selection belongs to one unit; switching unit clears it.
  useEffect(() => setSelected((current) => (current?.level === level ? current : null)), [level]);

  // A new answer takes over the map only when it has something to draw.
  // Otherwise the previous map stays, which is less jarring than blanking it
  // for a question that happened to be answered in prose alone.
  function handleAnswer(turn: Turn) {
    if (turn.answer && hasMapContent(turn.answer.map_spec)) {
      setActiveTurn(turn);
    } else if (turn.answer) {
      setActiveTurn((current) => current ?? turn);
    }
  }

  const news = useMemo(
    () => (coverage ? { spec: newsSpec(coverage), note: newsNote(coverage) } : null),
    [coverage],
  );

  const spec = mode === "news" ? (news?.spec ?? null) : (activeTurn?.answer?.map_spec ?? null);
  const note = mode === "news" ? (news?.note ?? null) : (activeTurn?.answer?.survey_note ?? null);
  // An Ask answer built on the news window is about that index, not the registry survey.
  const fromNewsWindow = activeTurn?.answer?.fetches.some((f) => f.fetch.startsWith("news_"));

  const active = workspace === "network" ? "network" : mode;
  const tabs = (
    <div className="mode-tabs" role="tablist" aria-label="Panel">
      {TABS.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          aria-selected={active === tab.id}
          className={active === tab.id ? "is-active" : ""}
          onClick={() => {
            if (tab.id === "network") {
              setWorkspace("network");
              setNetworkOpened(true);
            } else {
              setMode(tab.id);
              setWorkspace("map");
            }
          }}
        >
          {tab.label}
        </button>
      ))}
    </div>
  );

  return (
    <>
      <div className="app" style={{ display: workspace === "map" ? undefined : "none" }}>
        <div className="side">
          {tabs}
          {mode === "news" ? (
            <NewsPanel
              view={view}
              onView={setView}
              includeMentioned={includeMentioned}
              onIncludeMentioned={setIncludeMentioned}
              summary={summary}
              coverage={coverage}
              error={newsError}
              selected={selected}
              onSelect={setSelected}
              onClear={() => setSelected(null)}
              level={level}
              municipalities={municipalities}
              countyNames={countyNames}
            />
          ) : (
            <ChatPanel
              turns={turns}
              onTurns={setTurns}
              onAnswer={handleAnswer}
              activeMapTurnId={activeTurn?.id ?? null}
              onRestoreMap={setActiveTurn}
            />
          )}
        </div>
        <main className="map-side">
          {mode !== "news" && (
            <SurveyBanner
              note={note}
              label={fromNewsWindow ? "News window · Media Cloud index" : undefined}
            />
          )}
          <MapPanel
            spec={spec}
            note={note}
            onSelect={(place) => {
              setSelected(place);
              setMode("news");
            }}
            onLevelChange={setLevel}
          />
        </main>
      </div>
      {/* Mounted on first visit and kept, so its layout and filters survive tab switches. */}
      {networkOpened && <NetworkView tabs={tabs} visible={workspace === "network"} />}
    </>
  );
}
