/**
 * The Network tab: who covers whom, as an Obsidian-style graph.
 *
 * Three regions: the control panel (toggles and sub-toggles), the stage (the
 * graph, map, flow or topics view, with search, counts and a legend), and a
 * detail drawer for whatever node is selected. The whole graph arrives in one
 * request and every control filters it locally. The dates are the one
 * exception: a range asks for the graph built from its days, since topic and
 * outlet totals are counted on the server, and each range is kept once loaded.
 *
 * The topics view answers a different question from the graph - not where an
 * outlet's stories are about, but what they are about - as an outlet x topic
 * matrix shaded on the same one-hue ramp the graph uses for coverage.
 */

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import {
  ApiError,
  boundariesUrl,
  fetchCounties,
  fetchMunicipalities,
  fetchNewsNetwork,
  fetchNewsStories,
} from "../api/client";
import type {
  County,
  Municipality,
  NetworkData,
  NetworkTopic,
  NewsPeriod,
  NewsStories,
  NewsWindow,
} from "../api/types";
import { displayNames } from "../map/names";
import { DateRange } from "../news/DateRange";
import { periodLabel } from "../news/period";
import { matchTowns, townOptions } from "../map/townMatch";
import { ControlsPanel } from "./ControlsPanel";
import {
  type BuiltGraph,
  COVERAGE_RAMP,
  DEFAULT_CONTROLS,
  type GraphNode,
  NODE_COLOURS,
  type NetworkControls,
  type TopicMatrix,
  buildGraph,
  buildTopicMatrix,
  facetCounts,
  neighbours,
  placeAllowed,
  quantileBreaks,
  rampFor,
  topicCounts,
} from "./graph";
import { CoverageMapCanvas, MAP_FILLS, type MapFocus } from "./CoverageMapCanvas";
import { FlowCanvas } from "./FlowCanvas";
import { type BuiltFlow, FLOW_COLOURS, buildFlow } from "./flow";
import { NetworkCanvas } from "./NetworkCanvas";
import "./network.css";

const STORAGE_KEY = "mnem.network.controls.v1";

/** A `?view=` naming a network view, so a link can open the map view directly. */
function viewFromUrl(): NetworkControls["view"] | null {
  const params = new URLSearchParams(window.location.search);
  if (params.get("tab") !== "network") return null;
  const view = params.get("view");
  return VIEWS.some((option) => option.id === view) ? (view as NetworkControls["view"]) : null;
}

function loadControls(): NetworkControls {
  const linked = viewFromUrl();
  const controls = loadSavedControls();
  return linked ? { ...controls, view: linked } : controls;
}

function loadSavedControls(): NetworkControls {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_CONTROLS;
    const saved = JSON.parse(raw) as Partial<NetworkControls>;
    // Merge so a control added later still gets its default.
    return {
      ...DEFAULT_CONTROLS,
      ...saved,
      // A view that no longer exists (the old Table view) opens the graph.
      view: VIEWS.some((option) => option.id === saved.view) ? saved.view! : "graph",
      outlets: { ...DEFAULT_CONTROLS.outlets, ...saved.outlets },
      places: { ...DEFAULT_CONTROLS.places, ...saved.places },
      links: {
        ...DEFAULT_CONTROLS.links,
        ...saved.links,
        scopes: { ...DEFAULT_CONTROLS.links.scopes, ...saved.links?.scopes },
      },
      look: { ...DEFAULT_CONTROLS.look, ...saved.look },
      flow: { ...DEFAULT_CONTROLS.flow, ...saved.flow },
      matrix: { ...DEFAULT_CONTROLS.matrix, ...saved.matrix },
    };
  } catch {
    return DEFAULT_CONTROLS;
  }
}

function saveControls(controls: NetworkControls) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(controls));
  } catch {
    // Private window or blocked storage: the view still works, it just forgets.
  }
}

function formatDate(value: string): string {
  const date = new Date(`${value}T12:00:00`);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

const VIEWS = [
  { id: "graph", label: "Graph" },
  { id: "map", label: "Map" },
  { id: "flow", label: "Flow" },
  { id: "topics", label: "Topics" },
] as const;

const LEGEND = [
  { label: "Statewide outlet", colour: NODE_COLOURS.statewide, shape: "circle" },
  { label: "Local outlet", colour: NODE_COLOURS.local, shape: "circle" },
  { label: "Town", colour: NODE_COLOURS.place, shape: "circle" },
  { label: "County-wide", colour: NODE_COLOURS.place, shape: "diamond" },
  { label: "No tagged story", colour: NODE_COLOURS.desert, shape: "circle" },
];

interface Props {
  tabs: ReactNode;
  visible: boolean;
  /** The days to build the graph from, shared with the News map. */
  period: NewsPeriod;
  onPeriod: (period: NewsPeriod) => void;
  /** The window's first and last days, which the date boxes keep to. */
  bounds: NewsWindow | null;
}

// Graphs kept for ranges already asked for; each is a couple of megabytes.
const KEPT_RANGES = 6;

export function NetworkView({ tabs, visible, period, onPeriod, bounds }: Props) {
  const [data, setData] = useState<NetworkData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updating, setUpdating] = useState(false);
  const kept = useRef(new Map<string, NetworkData>());
  const [controls, setControls] = useState<NetworkControls>(loadControls);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  // The town the map view's search last picked, until the reader clicks the map.
  const [mapFocus, setMapFocus] = useState<MapFocus | null>(null);
  // Geography for the map view, loaded the first time it opens. The browser
  // has usually cached the boundaries already, from the News map.
  const [geo, setGeo] = useState<{
    boundaries: unknown;
    municipalities: Municipality[];
    counties: County[];
  } | null>(null);

  // The graph for the chosen days. The one on screen stays until the new one
  // arrives, dimmed, so a range change never flashes an empty stage.
  useEffect(() => {
    const key = `${period.start ?? ""}|${period.end ?? ""}`;
    const known = kept.current.get(key);
    if (known) {
      setData(known);
      setUpdating(false);
      return;
    }
    let cancelled = false;
    setUpdating(true);
    fetchNewsNetwork(period)
      .then((result) => {
        kept.current.set(key, result);
        if (kept.current.size > KEPT_RANGES) {
          kept.current.delete(kept.current.keys().next().value!);
        }
        if (!cancelled) {
          setData(result);
          setError(null);
        }
      })
      .catch(
        (exc) => !cancelled && setError(exc instanceof ApiError ? exc.message : String(exc)),
      )
      .finally(() => !cancelled && setUpdating(false));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [period.start, period.end]);

  useEffect(() => saveControls(controls), [controls]);

  useEffect(() => {
    if (controls.view !== "map" || geo) return;
    Promise.all([
      fetch(boundariesUrl("town")).then((r) => {
        if (!r.ok) throw new Error("No boundary set has been ingested yet.");
        return r.json();
      }),
      fetchMunicipalities(),
      fetchCounties(),
    ])
      .then(([boundaries, munis, counties]) =>
        setGeo({ boundaries, municipalities: munis.municipalities, counties: counties.counties }),
      )
      .catch((exc) => setError(exc instanceof ApiError ? exc.message : String(exc)));
  }, [controls.view, geo]);

  const graph: BuiltGraph = useMemo(
    () =>
      data
        ? buildGraph(data, controls)
        : {
            nodes: [],
            links: [],
            stats: { outlets: 0, places: 0, deserts: 0, links: 0, stories: 0 },
            groupsOf: new Map(),
            topicOf: new Map(),
            inView: new Set(),
          },
    [data, controls],
  );
  // The counts beside each filter choice, under every other filter.
  const facets = useMemo(() => (data ? facetCounts(data, controls) : null), [data, controls]);
  const storyIndex = useMemo(
    () => new Map((data?.story_ids ?? []).map((id, index) => [id, index])),
    [data],
  );
  const selected = graph.nodes.find((node) => node.id === selectedId) ?? null;

  // A filter that removes the selected node clears the selection.
  useEffect(() => {
    if (selectedId && !selected) setSelectedId(null);
  }, [selectedId, selected]);

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (q.length < 2) return [];
    return graph.nodes
      .filter((node) => node.name.toLowerCase().includes(q))
      .sort((a, b) => b.value - a.value)
      .slice(0, 8);
  }, [query, graph.nodes]);

  const placeNames = useMemo(() => (geo ? displayNames(geo.municipalities) : {}), [geo]);
  // In the map view the search finds any town, as on the News map, story or not.
  const townSearchOptions = useMemo(
    () =>
      geo
        ? townOptions(
            geo.municipalities,
            Object.fromEntries(geo.counties.map((county) => [county.geoid, county.name])),
          )
        : [],
    [geo],
  );
  const nodeById = useMemo(() => new Map(graph.nodes.map((node) => [node.id, node])), [graph]);
  const townMatches = useMemo(
    () => (controls.view === "map" ? matchTowns(townSearchOptions, query) : []),
    [controls.view, townSearchOptions, query],
  );
  const townBreaks = useMemo(
    () =>
      quantileBreaks(
        // The same towns, so the same breaks, as the map's own shading.
        graph.nodes
          .filter((n) => (n.kind === "town" || n.kind === "desert") && n.place)
          .map((n) => n.value),
      ),
    [graph],
  );
  // Towns the place and county filters keep, so the map can tell "no story
  // under these filters" from "left out by them".
  const allowedTowns = useMemo(
    () =>
      new Set(
        (data?.places ?? [])
          .filter((place) => place.kind === "town" && placeAllowed(place, controls))
          .map((place) => place.geoid),
      ),
    [data, controls],
  );

  const stats = graph.stats;
  const look = controls.look;
  const view = controls.view;

  const countyNames = useMemo(
    () =>
      Object.fromEntries(
        (data?.places ?? []).filter((p) => p.kind === "county").map((p) => [p.geoid, p.name]),
      ),
    [data],
  );
  const flow = useMemo(
    () =>
      data
        ? buildFlow(data, controls, countyNames, graph)
        : { nodes: [], links: [], counties: [], total: 0, merged: 0 },
    [data, controls, countyNames, graph],
  );
  const matrix: TopicMatrix = useMemo(
    () =>
      data ? buildTopicMatrix(data, controls, graph) : { columns: [], rows: [], breaks: [] },
    [data, controls, graph],
  );
  const topicsById = useMemo(
    () => new Map((data?.topics ?? []).map((topic) => [topic.id, topic])),
    [data],
  );

  // From a matrix cell or a drawer row: that outlet, that topic, in the graph.
  const focusTopic = (outletId: string, topic: string) => {
    setControls({
      ...controls,
      view: "graph",
      hiddenTopics: (data?.topics ?? []).map((t) => t.id).filter((id) => id !== topic),
    });
    setSelectedId(outletId);
  };

  const header = (
    <div className="nw-head">
      {tabs}
      <h1>Coverage network</h1>
      <p>
        {data?.window
          ? `${data.period ? `Showing ${periodLabel(data.period, data.window)} of ` : ""}${formatDate(data.window.start)} – ${formatDate(data.window.end)} · `
          : ""}
        {data
          ? `${(data.breakdown?.find((row) => row.id === "on_map")?.stories ?? data.tagged_groups).toLocaleString()} of ${data.total_groups.toLocaleString()} stories are about a Maine place`
          : "Loading…"}
      </p>
    </div>
  );

  return (
    <div className="network-root" style={{ display: visible ? undefined : "none" }}>
      <ControlsPanel
        data={data}
        controls={controls}
        facets={facets}
        onChange={setControls}
        header={header}
      />

      <main className={`nw-stage${updating ? " is-updating" : ""}`} aria-busy={updating}>
        <div className="nw-toolbar">
          <div className="nw-search-col">
            <div className="nw-search" style={{ visibility: view === "flow" ? "hidden" : undefined }}>
              <input
                type="search"
                placeholder={view === "map" ? "Find a town…" : "Find an outlet or town…"}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label={view === "map" ? "Find a town" : "Find an outlet or town"}
              />
              {view === "map" && townMatches.length > 0 && (
                <ul className="nw-results">
                  {townMatches.map((town) => {
                    const node = nodeById.get(`p:${town.geoid}`);
                    const stories = node?.value ?? 0;
                    return (
                      <li key={town.geoid}>
                        <button
                          type="button"
                          onClick={() => {
                            // Zoom there; open the drawer only if there is a story to show.
                            setMapFocus({ geoid: town.geoid, at: Date.now() });
                            setSelectedId(stories > 0 ? `p:${town.geoid}` : null);
                            setQuery("");
                          }}
                        >
                          <i
                            style={{
                              background: stories > 0 ? rampFor(stories, townBreaks) : MAP_FILLS.none,
                            }}
                          />
                          <span>
                            {town.name}
                            {town.county && <small>{town.county}</small>}
                          </span>
                          <em>{stories}</em>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
              {view === "map" && query.trim() !== "" && townMatches.length === 0 && (
                <ul className="nw-results">
                  <li className="nw-results-empty">No Maine town matches “{query.trim()}”</li>
                </ul>
              )}
              {view !== "map" && matches.length > 0 && (
                <ul className="nw-results">
                  {matches.map((node) => (
                    <li key={node.id}>
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedId(node.id);
                          setQuery("");
                        }}
                      >
                        <i style={{ background: node.colour }} />
                        <span>{node.name}</span>
                        <em>{node.value}</em>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            {bounds && <DateRange compact bounds={bounds} value={period} onChange={onPeriod} />}
          </div>

          {data && view === "flow" && (
            <div className="nw-stats">
              <span>
                <strong>{flow.total.toLocaleString()}</strong> stories
              </span>
              <span>
                <strong>{flow.counties.length}</strong>{" "}
                {controls.flow.unit === "town" ? "towns" : "counties"} covered
              </span>
            </div>
          )}
          {data && view === "topics" && (
            <div className="nw-stats">
              <span>
                <strong>{matrix.rows.length}</strong> outlets
              </span>
              <span>
                <strong>{matrix.columns.length}</strong> topics
              </span>
              <span>
                <strong>
                  {matrix.columns.reduce((sum, c) => sum + c.inScope, 0).toLocaleString()}
                </strong>{" "}
                stories
              </span>
            </div>
          )}
          {data && view !== "flow" && view !== "topics" && (
            <div className="nw-stats">
              <span>
                <strong>{stats.stories.toLocaleString()}</strong> stories
              </span>
              <span>
                <strong>{stats.outlets}</strong> outlets
              </span>
              <span>
                <strong>{stats.places}</strong> places
              </span>
              <span>
                <strong>{stats.links.toLocaleString()}</strong> links
              </span>
              {controls.places.deserts && (
                <span>
                  <strong>{stats.deserts}</strong> with no story
                </span>
              )}
            </div>
          )}

          <div className="nw-segmented nw-viewtoggle" role="radiogroup" aria-label="View">
            {VIEWS.map((option) => (
              <label key={option.id} className={view === option.id ? "is-on" : ""}>
                <input
                  type="radio"
                  checked={view === option.id}
                  onChange={() => setControls({ ...controls, view: option.id })}
                />
                {option.label}
              </label>
            ))}
          </div>
        </div>

        {error && <div className="nw-error">{error}</div>}

        <div
          className="nw-canvas-wrap"
          style={{ display: controls.view === "graph" ? undefined : "none" }}
        >
          <NetworkCanvas
            graph={graph}
            look={look}
            selectedId={selectedId}
            visible={visible && controls.view === "graph"}
            onSelect={setSelectedId}
          />
          {data && graph.links.length === 0 && (
            <div className="nw-empty">
              Nothing matches these filters. Loosen a toggle on the left.
            </div>
          )}
          <div className="nw-legend">
            {LEGEND.filter(
              (entry) => entry.label !== "No tagged story" || controls.places.deserts,
            ).map((entry) => (
              <div key={entry.label}>
                <i
                  className={entry.shape === "diamond" ? "is-diamond" : ""}
                  style={{
                    background:
                      look.colourBy === "coverage" && entry.label.includes("outlet")
                        ? NODE_COLOURS.neutralOutlet
                        : entry.colour,
                  }}
                />
                {entry.label}
              </div>
            ))}
            {look.colourBy === "coverage" && (
              <div className="nw-legend-ramp">
                <span>fewer</span>
                <b />
                <span>more stories</span>
              </div>
            )}
            <p>Size and link width grow with stories. Hover to focus; drag, scroll to zoom.</p>
          </div>
        </div>

        {view === "map" && (
          <div className="nw-canvas-wrap">
            {geo ? (
              <CoverageMapCanvas
                graph={graph}
                boundaries={geo.boundaries}
                names={placeNames}
                allowedTowns={allowedTowns}
                selectedId={selectedId}
                focus={mapFocus}
                visible={visible}
                onSelect={(id) => {
                  setSelectedId(id);
                  setMapFocus(null);
                }}
              />
            ) : (
              <div className="nw-empty">Loading the map…</div>
            )}
            <div className="nw-legend">
              <div className="nw-legend-ramp">
                <span>fewer</span>
                <b />
                <span>more stories</span>
              </div>
              <div>
                <i style={{ background: MAP_FILLS.none, outline: "1px solid #c9ced6" }} />
                No story under these filters
              </div>
              {controls.places.deserts && (
                <div>
                  <i style={{ background: NODE_COLOURS.desert, outline: "1px solid #c9ced6" }} />
                  No tagged story
                </div>
              )}
              <div>
                <i style={{ background: MAP_FILLS.filtered, outline: "1px solid #c9ced6" }} />
                Left out by a place or county filter
              </div>
              <p>
                Each town is shaded by its stories from the outlets, scopes and topics chosen on
                the left; a story counts once, however many outlets ran it. Hover a town for who
                covers it, click for its stories. Drag to pan, scroll to zoom.
              </p>
            </div>
          </div>
        )}

        {view === "flow" && (
          <FlowWorkspace
            flow={flow}
            controls={controls}
            onControls={setControls}
            visible={visible}
            onOpenPlace={(geoid) => {
              setControls({ ...controls, view: "graph" });
              setSelectedId(`p:${geoid}`);
            }}
          />
        )}

        {view === "topics" && (
          <TopicMatrixView
            matrix={matrix}
            controls={controls}
            onControls={setControls}
            onSelect={setSelectedId}
            onFocusTopic={focusTopic}
          />
        )}

      </main>

      {selected && view !== "flow" && (
        <DetailDrawer
          node={selected}
          related={neighbours(graph, selected.id)}
          includeMentioned={controls.links.mentions}
          period={period}
          inView={graph.groupsOf.get(selected.id)}
          storyIndex={storyIndex}
          topics={topicCounts(graph, selected.id)}
          topicsById={topicsById}
          onSelect={setSelectedId}
          onFocusTopic={focusTopic}
          onClose={() => setSelectedId(null)}
        />
      )}
    </div>
  );
}

function DetailDrawer({
  node,
  related,
  includeMentioned,
  period,
  inView,
  storyIndex,
  topics,
  topicsById,
  onSelect,
  onFocusTopic,
  onClose,
}: {
  node: GraphNode;
  related: { node: GraphNode; value: number }[];
  includeMentioned: boolean;
  /** The graph's days, so the list is fetched for them alone. */
  period: NewsPeriod;
  /** The stories behind this node's count, as indexes into story_ids. */
  inView: Set<number> | undefined;
  storyIndex: Map<string, number>;
  /** This node's stories in view by main topic; they add up to its count. */
  topics: [string, number][];
  topicsById: Map<string, NetworkTopic>;
  onSelect: (id: string) => void;
  onFocusTopic: (outletId: string, topic: string) => void;
  onClose: () => void;
}) {
  const [stories, setStories] = useState<NewsStories | null>(null);
  const placeGeoid = node.place?.geoid;

  useEffect(() => {
    setStories(null);
    if (!placeGeoid) return;
    let cancelled = false;
    // Every story about the place, in every scope, so the filter below sees
    // all the stories the count may include and never works on a page.
    fetchNewsStories(placeGeoid, "about", includeMentioned, 1000, true, period)
      .then((result) => !cancelled && setStories(result))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [placeGeoid, includeMentioned, period]);

  const outlet = node.outlet;
  const topicName = (id: string | null) => (id ? (topicsById.get(id)?.short ?? id) : null);
  // The place's stories under the filters: exactly the stories behind its
  // count, so the list, its length and the topic mix agree with the views.
  const shownStories = useMemo(
    () =>
      (stories?.stories ?? []).filter((story) => {
        const index = storyIndex.get(story.group_id);
        return index !== undefined && (inView?.has(index) ?? false);
      }),
    [stories, storyIndex, inView],
  );
  const outletTopics = topics.map(([topic, count]) => ({
    topic,
    count,
    share: node.value ? count / node.value : 0,
  }));
  const placeTopics = topics;
  const kindLabel =
    node.kind === "outlet"
      ? outlet?.reach === "statewide"
        ? "Statewide outlet"
        : "Local outlet"
      : node.kind === "county"
        ? "County-wide"
        : node.kind === "desert"
          ? "No tagged story"
          : "Town";

  return (
    <aside className="nw-drawer" aria-label={`Details for ${node.name}`}>
      <header>
        <span className="nw-kind">
          <i style={{ background: node.colour }} />
          {kindLabel}
        </span>
        <button type="button" className="nw-close" onClick={onClose} aria-label="Close">
          ×
        </button>
      </header>
      <h2>{node.name}</h2>
      {outlet ? (
        <p className="nw-meta">
          {outlet.home_town ? `Based in ${outlet.home_town}` : "Home town not recorded"}
          {outlet.home_town && !outlet.verified && <span className="nw-flag">unverified</span>}
        </p>
      ) : (
        <p className="nw-meta">{node.county}</p>
      )}

      <div className="nw-figures">
        <div>
          <strong>{node.value}</strong>
          <span>stories in view</span>
        </div>
        <div>
          <strong>{related.length}</strong>
          <span>{outlet ? "places reached" : "outlets covering"}</span>
        </div>
        {outlet && (
          <div>
            <strong>{outlet.stories}</strong>
            <span>copies in the window, before filters</span>
          </div>
        )}
      </div>

      {related.length > 0 && (
        <>
          <h3>{outlet ? "Places reached" : "Covered by"}</h3>
          <ul className="nw-related">
            {related.slice(0, 40).map(({ node: other, value }) => (
              <li key={other.id}>
                <button type="button" onClick={() => onSelect(other.id)}>
                  <i style={{ background: other.colour }} />
                  <span>{other.name}</span>
                  <em>{value}</em>
                  <b style={{ width: `${(value / (related[0]?.value || 1)) * 100}%` }} />
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      {outlet && outletTopics.length > 0 && (
        <>
          <h3>Topics</h3>
          <ul className="nw-related">
            {outletTopics.map((cell) => (
              <li key={cell.topic}>
                <button
                  type="button"
                  onClick={() => onFocusTopic(node.id, cell.topic)}
                  title={`Show only ${topicsById.get(cell.topic)?.label ?? cell.topic} in the graph`}
                >
                  <span>{topicsById.get(cell.topic)?.label ?? cell.topic}</span>
                  <em>
                    {cell.count} · {Math.round(cell.share * 100)}%
                  </em>
                  <b style={{ width: `${(cell.count / (outletTopics[0]?.count || 1)) * 100}%` }} />
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      {placeGeoid && (
        <>
          <h3>Stories</h3>
          {!stories && <p className="nw-meta">Loading…</p>}
          {placeTopics.length > 0 && (
            <p className="nw-topic-mix">
              {placeTopics.map(([topic, n]) => (
                <span key={topic}>
                  {topicName(topic) ?? "Unclassified"} <em>{n}</em>
                </span>
              ))}
            </p>
          )}
          {stories && shownStories.length === 0 && (
            <p className="nw-meta">No story about this place under these filters.</p>
          )}
          {shownStories.length > 30 && (
            <p className="nw-meta">The newest 30 of {shownStories.length}.</p>
          )}
          <ul className="nw-stories">
            {shownStories.slice(0, 30).map((story) => (
              <li key={story.group_id}>
                <a href={story.url} target="_blank" rel="noreferrer">
                  {story.title}
                </a>
                <span>
                  {formatDate(story.published_at.slice(0, 10))} · {story.outlets.join(", ")}
                  {story.role === "mentioned" ? " · mentioned" : ""}
                  {story.topic && (
                    <span
                      className="nw-topic-tag"
                      title={[story.topic, ...story.also_topics]
                        .map((t) => topicsById.get(t)?.label ?? t)
                        .join(" · ")}
                    >
                      {topicName(story.topic)}
                      {story.also_topics.length > 0 && ` +${story.also_topics.length}`}
                    </span>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </aside>
  );
}

function FlowWorkspace({
  flow,
  controls,
  onControls,
  visible,
  onOpenPlace,
}: {
  flow: BuiltFlow;
  controls: NetworkControls;
  onControls: (next: NetworkControls) => void;
  visible: boolean;
  onOpenPlace: (geoid: string) => void;
}) {
  const town = controls.flow.unit === "town";
  const noun = town ? "town" : "county";
  const setFlow = (patch: Partial<NetworkControls["flow"]>) =>
    onControls({ ...controls, flow: { ...controls.flow, ...patch } });
  const focusCounty = (geoid: string) =>
    onControls({
      ...controls,
      counties: controls.counties.length === 1 && controls.counties[0] === geoid ? [] : [geoid],
    });
  const pct = (part: number, whole: number) => (whole ? Math.round((part / whole) * 100) : 0);
  const unitLabel = town ? "Town" : "County";

  return (
    <div className="nw-flow">
      <div className="nw-flowbar">
        <div className="nw-segmented" role="radiogroup" aria-label="Unit">
          {(["county", "town"] as const).map((unit) => (
            <label key={unit} className={controls.flow.unit === unit ? "is-on" : ""}>
              <input
                type="radio"
                checked={controls.flow.unit === unit}
                onChange={() => setFlow({ unit })}
              />
              {unit === "county" ? "By county" : "By town"}
            </label>
          ))}
        </div>
        <div className="nw-segmented" role="radiogroup" aria-label="Columns">
          {[
            { value: false, label: `${unitLabel} → ${unitLabel}` },
            { value: true, label: `${unitLabel} → Outlet → ${unitLabel}` },
          ].map((option) => (
            <label
              key={String(option.value)}
              className={controls.flow.outletsColumn === option.value ? "is-on" : ""}
            >
              <input
                type="radio"
                checked={controls.flow.outletsColumn === option.value}
                onChange={() => setFlow({ outletsColumn: option.value })}
              />
              {option.label}
            </label>
          ))}
        </div>
        <label className="nw-inline-switch">
          <span className="nw-switch">
            <input
              type="checkbox"
              checked={controls.flow.crossCountyOnly}
              onChange={(e) => setFlow({ crossCountyOnly: e.target.checked })}
            />
            <span className="nw-switch-track" aria-hidden="true" />
          </span>
          Only coverage from other {town ? "towns" : "counties"}
        </label>
        {town && (
          <label className="nw-inline-switch">
            <span className="nw-switch">
              <input
                type="checkbox"
                checked={controls.flow.showOther}
                onChange={(e) => setFlow({ showOther: e.target.checked })}
              />
              <span className="nw-switch-track" aria-hidden="true" />
            </span>
            Other towns
          </label>
        )}
        {town && (
          <label className="nw-inline-range">
            <span>
              Top <strong>{controls.flow.topTowns}</strong> towns
            </span>
            <input
              type="range"
              min={5}
              max={60}
              step={5}
              value={controls.flow.topTowns}
              onChange={(e) => setFlow({ topTowns: Number(e.target.value) })}
            />
          </label>
        )}
        <div className="nw-flow-key">
          {!controls.flow.outletsColumn && (
            <span>
              <i style={{ background: FLOW_COLOURS.inCounty }} />
              Same-{noun} newsroom
            </span>
          )}
          <span>
            <i style={{ background: FLOW_COLOURS.statewide }} />
            Statewide outlet
          </span>
          <span>
            <i style={{ background: FLOW_COLOURS.local }} />
            Local outlet
          </span>
        </div>
      </div>

      <div className="nw-flow-body">
        <div className="nw-flow-canvas">
          <div className="nw-flow-axis">
            <span>Newsroom based in</span>
            {controls.flow.outletsColumn && <span>Outlet</span>}
            <span>Story is about</span>
          </div>
          <div className="nw-flow-chart">
            <FlowCanvas
              flow={flow}
              outletsColumn={controls.flow.outletsColumn}
              dense={town}
              visible={visible}
            />
            {flow.links.length === 0 && (
              <div className="nw-empty">Nothing matches these filters.</div>
            )}
          </div>
          {town && flow.merged > 0 && (
            <p className="nw-flow-note">
              {controls.flow.showOther
                ? `${flow.merged} quieter towns are merged into “Other ${flow.merged} towns”.`
                : `${flow.merged} quieter towns are hidden from the chart.`}{" "}
              Every town still counts in the totals and the ranking.
            </p>
          )}
        </div>

        <aside className="nw-reliance">
          <h3>Where each {noun}&apos;s coverage comes from</h3>
          <p>
            {town
              ? "Share of stories about the town from newsrooms based in that town, and from newsrooms anywhere in its county. Busiest first; click to see it in the graph."
              : "Share of stories about the county by where the newsroom is based. Most reliant on outside newsrooms first. Click to focus."}
          </p>
          <ul>
            {flow.counties.slice(0, town ? 80 : undefined).map((place) => {
              const focused =
                !town && controls.counties.length === 1 && controls.counties[0] === place.geoid;
              return (
                <li key={place.geoid}>
                  <button
                    type="button"
                    className={focused ? "is-on" : ""}
                    onClick={() => (town ? onOpenPlace(place.geoid) : focusCounty(place.geoid))}
                    title={`${place.inCounty} same-${noun} · ${place.statewide} statewide · ${place.otherLocal} other local`}
                  >
                    <span className="nw-rel-name">{place.name}</span>
                    <span className="nw-rel-pct">
                      {pct(place.inCounty, place.total)}%<small> home</small>
                      {town && (
                        <small className="nw-rel-county">
                          {" "}
                          · {pct(place.sameCounty, place.total)}% county
                        </small>
                      )}
                    </span>
                    <span className="nw-rel-bar" aria-hidden="true">
                      <b
                        style={{
                          width: `${pct(place.inCounty, place.total)}%`,
                          background: FLOW_COLOURS.inCounty,
                        }}
                      />
                      <b
                        style={{
                          width: `${pct(place.statewide, place.total)}%`,
                          background: FLOW_COLOURS.statewide,
                        }}
                      />
                      <b
                        style={{
                          width: `${pct(place.otherLocal, place.total)}%`,
                          background: FLOW_COLOURS.local,
                        }}
                      />
                    </span>
                    <span className="nw-rel-total">{place.total}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </aside>
      </div>
    </div>
  );
}

function TopicMatrixView({
  matrix,
  controls,
  onControls,
  onSelect,
  onFocusTopic,
}: {
  matrix: TopicMatrix;
  controls: NetworkControls;
  onControls: (next: NetworkControls) => void;
  onSelect: (id: string) => void;
  onFocusTopic: (outletId: string, topic: string) => void;
}) {
  const [hover, setHover] = useState<{
    row: number;
    col: number;
    x: number;
    y: number;
  } | null>(null);
  const measure = controls.matrix.measure;
  const show = (value: number) =>
    measure === "share" ? `${Math.round(value * 100)}%` : value.toLocaleString();

  const point = (row: number, col: number, target: HTMLElement) => {
    const rect = target.getBoundingClientRect();
    setHover({ row, col, x: rect.left + rect.width / 2, y: rect.top });
  };
  const hovered = hover ? matrix.rows[hover.row] : undefined;
  const hoveredCell = hover && hovered ? hovered.cells[hover.col] : undefined;
  const hoveredColumn = hover ? matrix.columns[hover.col] : undefined;

  return (
    <div className="nw-matrix">
      <div className="nw-flowbar">
        <div className="nw-segmented" role="radiogroup" aria-label="Cell value">
          {(
            [
              { value: "share", label: "Share of outlet's stories" },
              { value: "count", label: "Story count" },
            ] as const
          ).map((option) => (
            <label key={option.value} className={measure === option.value ? "is-on" : ""}>
              <input
                type="radio"
                checked={measure === option.value}
                onChange={() => onControls({ ...controls, matrix: { measure: option.value } })}
              />
              {option.label}
            </label>
          ))}
        </div>
        <div className="nw-legend-ramp nw-matrix-ramp" aria-hidden="true">
          <span>{measure === "share" ? "smaller share" : "fewer"}</span>
          <b />
          <span>{measure === "share" ? "larger share" : "more stories"}</span>
        </div>
      </div>

      <div className="nw-table-wrap" onScroll={() => setHover(null)}>
        <table className="nw-table nw-matrix-table">
          <thead>
            <tr>
              <th>Outlet</th>
              {matrix.columns.map((column) => (
                <th key={column.id} className="nw-col" title={`${column.label} (${column.covers})`}>
                  <span>{column.short}</span>
                  <small>{column.inScope.toLocaleString()}</small>
                </th>
              ))}
              <th className="num">
                <span>Stories</span>
              </th>
            </tr>
          </thead>
          <tbody onMouseLeave={() => setHover(null)}>
            {matrix.rows.map((row, r) => (
              <tr key={row.outlet.id}>
                <td>
                  <button type="button" onClick={() => onSelect(row.outlet.id)}>
                    <i
                      style={{
                        background:
                          row.outlet.reach === "statewide"
                            ? NODE_COLOURS.statewide
                            : NODE_COLOURS.local,
                      }}
                    />
                    {row.outlet.domain}
                  </button>
                </td>
                {row.cells.map((cell, c) => {
                  const value = cell[measure];
                  const step =
                    cell.count > 0
                      ? COVERAGE_RAMP.indexOf(
                          rampFor(value, matrix.breaks) as (typeof COVERAGE_RAMP)[number],
                        )
                      : -1;
                  const column = matrix.columns[c];
                  return (
                    <td
                      key={cell.topic}
                      className={`nw-cell${step >= 2 ? " is-light" : ""}${cell.count ? "" : " is-empty"}`}
                      style={step >= 0 ? { background: COVERAGE_RAMP[step] } : undefined}
                    >
                      <button
                        type="button"
                        disabled={cell.count === 0}
                        aria-label={`${row.outlet.domain}, ${column.label}: ${cell.count} stories, ${Math.round(cell.share * 100)}% of its stories in view`}
                        onMouseEnter={(e) => point(r, c, e.currentTarget)}
                        onFocus={(e) => point(r, c, e.currentTarget)}
                        onBlur={() => setHover(null)}
                        onClick={() => onFocusTopic(row.outlet.id, cell.topic)}
                      >
                        {cell.count > 0 ? show(value) : "·"}
                      </button>
                    </td>
                  );
                })}
                <td className="num">{row.total.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {matrix.rows.length === 0 && (
          <div className="nw-empty">
            Nothing matches these filters. Loosen a toggle on the left.
          </div>
        )}
        <p className="nw-caveat">
          Each story counts once, under its main topic, and only when it is in view: every filter
          on the left applies, places and counties included, so a row adds up to the outlet&apos;s
          count in the graph and map. Column figures are distinct stories across all outlets.
          Click a cell to see that outlet&apos;s stories on that topic in the graph.
        </p>
      </div>

      {hover && hovered && hoveredCell && hoveredColumn && (
        <div className="nw-tooltip" style={{ left: hover.x, top: hover.y }} role="tooltip">
          <strong>{hovered.outlet.domain}</strong>
          <span>{hoveredColumn.label}</span>
          <span>
            {hoveredCell.count.toLocaleString()} {hoveredCell.count === 1 ? "story" : "stories"} ·{" "}
            {Math.round(hoveredCell.share * 100)}% of its {hovered.total.toLocaleString()} in view
          </span>
        </div>
      )}
    </div>
  );
}
