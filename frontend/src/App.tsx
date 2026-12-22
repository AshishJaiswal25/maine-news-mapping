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
  describeFailure,
  fetchCounties,
  fetchDistricts,
  fetchMunicipalities,
  fetchNewsCoverage,
  fetchNewsDeserts,
  fetchNewsSummary,
  retrying,
} from "./api/client";
import type {
  DistrictsResponse,
  FocusPlace,
  MapSpec,
  Municipality,
  NewsCoverage,
  NewsDeserts,
  NewsMapView,
  NewsPeriod,
  NewsSummary,
  NewsView,
  SelectedPlace,
  SurveyNote,
} from "./api/types";
import { ChatPanel } from "./chat/ChatPanel";
import { clearTurns, loadTurns, saveTurns } from "./chat/history";
import type { Turn } from "./chat/Message";
import { markRevealed } from "./chat/useReveal";
import { MapPanel } from "./map/MapPanel";
import { hasMapContent } from "./map/applySpec";
import { type DesertFilter, desertSpec } from "./map/deserts";
import { NetworkView } from "./network/NetworkView";
import { DateRange } from "./news/DateRange";
import { displayNames } from "./map/names";
import { FrontPage } from "./news/FrontPage";
import { FALLBACK_TOPICS } from "./news/paper";
import { NewsPanel } from "./news/NewsPanel";
import { ALL_DAYS, hasPeriod } from "./news/period";
import { type EntryTarget, Landing } from "./landing/Landing";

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
      district_values: coverage.district_values ?? null,
      geojson: null,
    },
    renderer: {
      type: "class_breaks",
      field: null,
      breaks: coverage.breaks,
      county_breaks: coverage.county_breaks,
      district_breaks: coverage.district_breaks,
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

function newsNote(caveat: string): SurveyNote {
  return {
    completeness: "scoped",
    scopes_surveyed: [],
    last_surveyed_at: null,
    outlets_in_registry: 0,
    pending_review: 0,
    caveat,
  };
}

/** The tab a `?tab=` value names, or null for the front page. */
function tabFromUrl(): EntryTarget | null {
  const tab = new URLSearchParams(window.location.search).get("tab");
  if (tab === "network" || tab === "ask") return tab;
  return tab === null ? null : "news";
}

const URL_TAB: Record<EntryTarget, string> = { news: "map", network: "network", ask: "ask" };

/**
 * The town a `?paper=` link opens as a front page, and a day of the week to
 * open on (`&week=`), so a front page can be sent as a link.
 */
function paperFromUrl(): { geoid: string; day: string | null } | null {
  const params = new URLSearchParams(window.location.search);
  const geoid = params.get("paper");
  if (!geoid || !/^\d{10}$/.test(geoid)) return null;
  const day = params.get("week");
  return { geoid, day: day && /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : null };
}

/** The news map view a `?view=` value names, so a link can open the desert map. */
function viewFromUrl(): NewsMapView {
  const view = new URLSearchParams(window.location.search).get("view");
  return view === "deserts" || view === "published" ? view : "about";
}

export default function App() {
  // A link with `?tab=` opens that tab directly; a bare link opens the front
  // page, which sits over the app so the map loads while it is read.
  const initialTab = tabFromUrl();
  const [entered, setEntered] = useState(initialTab !== null);
  const [mode, setMode] = useState<Mode>(initialTab === "ask" ? "ask" : "news");
  // The network replaces the whole layout rather than the map's contents, so
  // the map itself is never touched: it stays mounted, hidden, and comes back
  // exactly as it was left.
  const startOnNetwork = initialTab === "network";
  const [workspace, setWorkspace] = useState<Workspace>(startOnNetwork ? "network" : "map");
  const [networkOpened, setNetworkOpened] = useState(startOnNetwork);

  // A question chosen on the front page, placed in the Ask box for the reader
  // to send. Keyed so choosing the same question twice still fills the box.
  const [seed, setSeed] = useState<{ text: string; id: number } | null>(null);

  // A town's week as a newspaper front page: a full-page sheet over the map,
  // in the same tab. A `?paper=` link opens one straight away, with its town
  // picked underneath, so closing it leaves that town in the panel.
  const [linkedPaper] = useState(paperFromUrl);
  const [paper, setPaper] = useState(linkedPaper);

  function openPaper(geoid: string) {
    setPaper({ geoid, day: null });
    // Its own history entry, so the browser's Back button closes it.
    window.history.pushState({ paper: true }, "", `?tab=map&paper=${geoid}`);
  }

  function closePaper() {
    if ((window.history.state as { paper?: boolean } | null)?.paper) {
      window.history.back();
    } else {
      setPaper(null);
      window.history.replaceState(null, "", "?tab=map");
    }
  }

  function showTab(target: EntryTarget) {
    if (target === "network") {
      setWorkspace("network");
      setNetworkOpened(true);
    } else {
      setMode(target);
      setWorkspace("map");
    }
  }

  function enter(target: EntryTarget, question?: string) {
    showTab(target);
    if (question) setSeed({ text: question, id: Date.now() });
    setEntered(true);
    window.history.pushState(null, "", `?tab=${URL_TAB[target]}`);
  }

  function leave() {
    setEntered(false);
    window.history.pushState(null, "", window.location.pathname);
  }

  // Back and forward move between the front page and the tabs.
  useEffect(() => {
    const onPop = () => {
      const tab = tabFromUrl();
      setEntered(tab !== null);
      if (tab) showTab(tab);
      setPaper(paperFromUrl());
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // Ask mode. The conversation is kept in this browser, so a refresh comes back
  // to it, with the last answer on the map; what was read before is not
  // animated again.
  const [restored] = useState(() => {
    const saved = loadTurns();
    markRevealed(saved.map((turn) => turn.id));
    return { turns: saved, last: [...saved].reverse().find((turn) => turn.answer) ?? null };
  });
  const [turns, setTurns] = useState<Turn[]>(restored.turns);
  const [activeTurn, setActiveTurn] = useState<Turn | null>(restored.last);
  // Where the Ask map should look: an answer's places, or one chip's place.
  // `at` makes the same request twice (a chip clicked again) fly again.
  const [askFocus, setAskFocus] = useState<{ geoids: string[]; at: number }>(() => ({
    geoids: (restored.last?.answer?.focus ?? []).map((place) => place.geoid),
    at: 0,
  }));

  useEffect(() => saveTurns(turns), [turns]);

  function newConversation() {
    setTurns([]);
    setActiveTurn(null);
    setAskFocus({ geoids: [], at: Date.now() });
    clearTurns();
  }

  // News mode.
  const [view, setView] = useState<NewsMapView>(viewFromUrl);
  // The desert view lists stories as "written about" does, so it reads that count.
  const coverageView: NewsView = view === "published" ? "published" : "about";
  const [includeMentioned, setIncludeMentioned] = useState(false);
  const [coverage, setCoverage] = useState<NewsCoverage | null>(null);
  const [deserts, setDeserts] = useState<NewsDeserts | null>(null);
  // The desert categories the town map shows; null shows them all.
  const [desertFilter, setDesertFilter] = useState<DesertFilter>(null);
  const [summary, setSummary] = useState<NewsSummary | null>(null);
  // The days the map and the panel count stories from. The desert map is
  // always the whole window, since its rule needs every day, so it ignores them.
  const [period, setPeriod] = useState<NewsPeriod>(ALL_DAYS);
  const shownPeriod = view === "deserts" ? ALL_DAYS : period;
  // The panel's counts for those days; null while they are the window's.
  const [periodSummary, setPeriodSummary] = useState<NewsSummary | null>(null);
  const [newsError, setNewsError] = useState<string | null>(null);
  const [selected, setSelected] = useState<SelectedPlace | null>(() =>
    linkedPaper ? { geoid: linkedPaper.geoid, name: "", level: "town" } : null,
  );
  const [level, setLevel] = useState<SelectedPlace["level"]>("town");
  const [municipalities, setMunicipalities] = useState<Municipality[]>([]);
  const [countyNames, setCountyNames] = useState<Record<string, string>>({});
  const [districts, setDistricts] = useState<DistrictsResponse | null>(null);

  useEffect(() => {
    retrying(() => fetchNewsSummary())
      .then(setSummary)
      .catch((exc) => setNewsError(describeFailure(exc)));
    fetchCounties()
      .then(({ counties }) =>
        setCountyNames(Object.fromEntries(counties.map((c) => [c.geoid, c.name]))),
      )
      .catch(() => undefined);
    // Loaded here rather than taken from the map, so the panel can name places
    // even when the map is slow to draw or cannot (no WebGL).
    fetchMunicipalities()
      .then((response) => setMunicipalities(response.municipalities))
      .catch(() => undefined);
    fetchDistricts()
      .then(setDistricts)
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    let cancelled = false;
    retrying(() => fetchNewsCoverage(coverageView, includeMentioned, period))
      .then((result) => {
        if (!cancelled) {
          setCoverage(result);
          setNewsError(null);
        }
      })
      .catch(
        (exc) => !cancelled && setNewsError(describeFailure(exc)),
      );
    return () => {
      cancelled = true;
    };
  }, [coverageView, includeMentioned, period]);

  useEffect(() => {
    if (!hasPeriod(shownPeriod)) {
      setPeriodSummary(null);
      return;
    }
    let cancelled = false;
    retrying(() => fetchNewsSummary(shownPeriod))
      .then((result) => !cancelled && setPeriodSummary(result))
      .catch(
        (exc) => !cancelled && setNewsError(describeFailure(exc)),
      );
    return () => {
      cancelled = true;
    };
  }, [shownPeriod]);

  // Loaded the first time the desert view opens, then kept: it changes only
  // when the data does, which is once a day.
  // A front page needs it too, for the town's category and population.
  const wantDeserts = view === "deserts" || paper !== null;
  useEffect(() => {
    if (!wantDeserts || deserts) return;
    retrying(fetchNewsDeserts)
      .then(setDeserts)
      .catch((exc) => {
        // A front page manages without it: only its category label waits on
        // it. Only the desert map itself needs to say it failed.
        if (view === "deserts") setNewsError(describeFailure(exc));
      });
  }, [wantDeserts, deserts, view]);

  // A town opened from a link is named once the town list arrives.
  const townNames = useMemo(() => displayNames(municipalities), [municipalities]);
  useEffect(() => {
    if (!selected || selected.name || municipalities.length === 0) return;
    setSelected({ ...selected, name: townNames[selected.geoid] ?? selected.geoid });
  }, [selected, municipalities, townNames]);

  // A selection belongs to one unit; switching unit clears it.
  useEffect(() => setSelected((current) => (current?.level === level ? current : null)), [level]);

  // Every answer takes over the map. One that draws something shows its own
  // map; one answered in prose alone shows the window's news map rather than
  // leaving an earlier question's map beside an answer it does not belong to.
  // Earlier answers can still be put back from their "Show this on the map".
  function handleAnswer(turn: Turn) {
    if (turn.answer) showTurn(turn);
  }

  // A turn on the map flies to every place it is about; a statewide one
  // shows the whole state.
  function showTurn(turn: Turn, place?: FocusPlace) {
    setActiveTurn(turn);
    setAskFocus({
      geoids: place ? [place.geoid] : (turn.answer?.focus ?? []).map((p) => p.geoid),
      at: Date.now(),
    });
  }

  const news = useMemo(() => {
    if (view === "deserts") {
      // The district legend says whether any of this chamber's districts is unshaded.
      const chamber = level === "house" || level === "senate" ? level : null;
      const district =
        chamber && districts ? { chamber, districts: districts.chambers[chamber] } : undefined;
      return deserts
        ? { spec: desertSpec(deserts, desertFilter, district), note: newsNote(deserts.caveat) }
        : null;
    }
    return coverage ? { spec: newsSpec(coverage), note: newsNote(coverage.caveat) } : null;
  }, [view, coverage, deserts, desertFilter, level, districts]);

  // An answer that drew nothing leaves the week's news map in place, rather than
  // a blank state map that would read as "nothing here was ever looked at".
  const answer = activeTurn?.answer;
  const answerDrew = answer != null && hasMapContent(answer.map_spec);
  const spec = mode === "news" || !answerDrew ? (news?.spec ?? null) : (answer?.map_spec ?? null);
  const note =
    mode === "news" || !answerDrew ? (news?.note ?? null) : (answer?.survey_note ?? null);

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
            showTab(tab.id);
            window.history.replaceState(null, "", `?tab=${URL_TAB[tab.id]}`);
          }}
        >
          {tab.label}
        </button>
      ))}
      <button type="button" className="mode-tabs-about" onClick={leave}>
        About
      </button>
    </div>
  );

  return (
    <>
      {!entered && (
        <Landing
          summary={summary}
          coverage={coverage}
          municipalities={municipalities}
          onEnter={enter}
        />
      )}
      <div className="app" style={{ display: workspace === "map" ? undefined : "none" }}>
        <div className="side">
          {tabs}
          {mode === "news" ? (
            <NewsPanel
              view={view}
              onView={setView}
              includeMentioned={includeMentioned}
              onIncludeMentioned={setIncludeMentioned}
              summary={periodSummary ?? summary}
              period={shownPeriod}
              coverage={coverage}
              deserts={deserts}
              desertFilter={desertFilter}
              onDesertFilter={setDesertFilter}
              error={newsError}
              selected={selected}
              onSelect={setSelected}
              onClear={() => setSelected(null)}
              onFrontPage={openPaper}
              level={level}
              municipalities={municipalities}
              countyNames={countyNames}
              districts={districts}
            />
          ) : (
            <ChatPanel
              turns={turns}
              onTurns={setTurns}
              onAnswer={handleAnswer}
              activeMapTurnId={activeTurn?.id ?? null}
              onRestoreMap={(turn) => showTurn(turn)}
              onFlyTo={showTurn}
              onNewConversation={newConversation}
              seed={seed}
            />
          )}
        </div>
        <main className="map-side">
          <MapPanel
            spec={spec}
            note={note}
            // A click browses the news for that place. In Ask the map belongs to
            // the answer, so a click there stays in Ask and keeps its map.
            onSelect={(place) => {
              if (mode === "news") setSelected(place);
            }}
            onLevelChange={setLevel}
            searchable={mode === "news"}
            belowSearch={
              mode === "news" && view !== "deserts" && summary?.window ? (
                <DateRange bounds={summary.window} value={period} onChange={setPeriod} />
              ) : null
            }
            // Ask zooms to the places an answer is about; the News map is the
            // reader's to move.
            focus={mode === "news" ? null : askFocus}
          />
        </main>
      </div>
      {/* Mounted on first visit and kept, so its layout and filters survive tab switches. */}
      {networkOpened && (
        <NetworkView
          tabs={tabs}
          visible={workspace === "network"}
          period={period}
          onPeriod={setPeriod}
          bounds={summary?.window ?? null}
        />
      )}
      {paper && (
        <FrontPage
          key={paper.geoid}
          geoid={paper.geoid}
          name={townNames[paper.geoid] ?? ""}
          day={paper.day}
          countyNames={countyNames}
          // The summary is slow on the hosted site; the map's own counts carry
          // the same window and arrive sooner.
          newsWindow={summary?.window ?? coverage?.window ?? null}
          topics={summary?.topics ?? FALLBACK_TOPICS}
          deserts={deserts}
          onWeek={(start) =>
            window.history.replaceState(
              window.history.state,
              "",
              `?tab=map&paper=${paper.geoid}&week=${start}`,
            )
          }
          onClose={closePaper}
        />
      )}
    </>
  );
}
