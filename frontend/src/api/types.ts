/**
 * Mirrors the Pydantic models in src/query/schemas.py and src/geo/schemas.py.
 *
 * Hand-written rather than generated, for now, because the surface is small and
 * a generator is another build step to keep working. If these drift from the
 * Python models the symptom is a runtime undefined rather than a type error, so
 * when the schema next changes, generating from /openapi.json is the better
 * trade.
 */

export type Completeness = "none" | "partial" | "scoped";

/** What has and has not been surveyed. Attached to every answer, never optional. */
export interface SurveyNote {
  completeness: Completeness;
  scopes_surveyed: string[];
  last_surveyed_at: string | null;
  outlets_in_registry: number;
  pending_review: number;
  caveat: string;
}

export interface FetchRecord {
  fetch: string;
  arguments: Record<string, unknown>;
  row_count: number;
  note: string | null;
}

export type MapLayerMode = "feature_service" | "value_join" | "inline_geojson";

export interface MapLayer {
  mode: MapLayerMode;
  feature_service_url: string | null;
  definition_expression: string | null;
  join_key: string;
  /** GEOID to value. The only per-message payload; geometry never travels here. */
  values: Record<string, number>;
  /**
   * County GEOID to value, when the source computed counties itself. Used in
   * place of summing towns, which double-counts anything spanning two towns.
   */
  county_values?: Record<string, number> | null;
  /**
   * Per chamber, district id ("H007") to value, when the source computed them
   * itself. Otherwise the map sums each district's towns.
   */
  district_values?: Partial<Record<Chamber, Record<string, number>>> | null;
  /** GEOID to category id, for a categorical map such as the desert view. */
  categories?: Record<string, string> | null;
  /** A comparison's counties, county GEOID to region key. */
  county_categories?: Record<string, string> | null;
  /** A comparison's districts, per chamber, district id to region key. */
  district_categories?: Partial<Record<Chamber, Record<string, string>>> | null;
  geojson: unknown | null;
}

export interface MapRenderer {
  type: "class_breaks" | "heatmap" | "graduated_symbol" | "simple" | "categories" | "regions";
  field: string | null;
  breaks: number[];
  /** "quiet" draws a measured zero in neutral grey rather than alarm red. */
  zero_style?: "alert" | "quiet";
  /** Class breaks for the county view, when county values are supplied. */
  county_breaks?: number[];
  /** Class breaks per chamber, when district values are supplied. */
  district_breaks?: Partial<Record<Chamber, number[]>>;
  /** "desert" shades the county view in the desert map's orange ramp. */
  ramp: "sequential" | "diverging" | "desert";
}

export interface MapSpec {
  status: "ready" | "unavailable";
  kind: "none" | "table" | "bar" | "choropleth" | "points";
  /** Why there is no map. Required whenever status is "unavailable". */
  reason: string | null;
  title: string;
  basemap: string;
  extent: string;
  layer: MapLayer | null;
  renderer: MapRenderer | null;
  legend: {
    title: string;
    show: boolean;
    /** Label for a measured zero, where "no coverage found" would overclaim. */
    zero_label?: string;
    /** Every unit was measured, so "not surveyed" never applies. */
    complete?: boolean;
    /** Ready-made entries, for maps whose legend is not a ramp of values. */
    entries?: { label: string; swatch: string; hatched: boolean }[];
    county_entries?: { label: string; swatch: string; hatched: boolean }[];
    district_entries?: { label: string; swatch: string; hatched: boolean }[];
  };
  popup: { title_field: string | null; fields: string[] };
  /** A comparison's regions, in the order the question named them. */
  regions?: { key: string; name: string }[];
  /** The unit the map switches to for this answer: counties for counties, and so on. */
  level?: MapLevel | null;
  label_field: string | null;
  value_field: string | null;
  caption: string | null;
}

/** A town or county an answer is about, with its News map story count. */
export interface FocusPlace {
  geoid: string;
  name: string;
  stories: number | null;
}

export type ChartId = "stories" | "per_resident" | "topics" | "weekly" | "deserts" | "outlets";

/** One region of a comparison: a place, or a named group of places. */
export interface CompareRegion {
  /** "r1" to "r4" in the order named, which fixes its colour; "maine" for the state or its rest. */
  key: string;
  name: string;
  kind: "town" | "county" | "house" | "senate" | "state" | "rest" | "group";
  parts: string[];
  population: number | null;
  stories: number;
}

/**
 * One chart, built from counts on the server. "bars": one value per region.
 * "grouped" and "stacked": one per category. "lines": one per week, the
 * categories being each week's Monday and the ids its Sunday.
 */
export interface CompareChart {
  id: ChartId;
  title: string;
  form: "bars" | "grouped" | "lines" | "stacked";
  unit: string;
  categories: string[];
  category_ids: string[];
  series: { region: string; values: (number | null)[] }[];
  note: string | null;
}

export interface Comparison {
  title: string;
  window: string;
  topic: string | null;
  regions: CompareRegion[];
  /** Every chart the numbers support. */
  charts: CompareChart[];
  /** The ones the answer leads with, in order; the rest sit behind "More charts". */
  shown: ChartId[];
}

export interface Answer {
  text: string;
  fetches: FetchRecord[];
  rows: Record<string, unknown>[];
  survey_note: SurveyNote;
  map_spec: MapSpec;
  /** The places the answer's fetches were scoped to; empty for a statewide question. */
  focus?: FocusPlace[];
  /** Set when the answer compares regions. */
  comparison?: Comparison | null;
  /** Said from the model's own knowledge, not the data; shown under its own tag. */
  general_knowledge?: string | null;
  unanswerable_reason: string | null;
}

/** One earlier turn, with the fetches an answer ran so a follow-up can see them. */
export interface HistoryTurn {
  role: "user" | "assistant";
  content: string;
  fetches?: { fetch: string; arguments: Record<string, unknown> }[];
}

export interface AskRequest {
  question: string;
  history: HistoryTurn[];
}

/** What the agent is doing, from `/ask/stream`, in words for the reader. */
export interface AskStep {
  label: string;
}

export type MuniType =
  "city" | "town" | "plantation" | "township" | "unorganized" | "reservation" | "gore" | "other";

export interface Municipality {
  geoid: string;
  name: string;
  full_name: string;
  muni_type: MuniType;
  county_fips: string;
  land_area_m2: number;
  water_area_m2: number;
  latitude: number;
  longitude: number;
}

export interface GeoManifest {
  vintage: string;
  fetched_at: string;
  municipality_count: number;
  geometry_count: number;
  simplify_offset: number;
  source: string;
}

export interface MunicipalitiesResponse {
  manifest: GeoManifest;
  municipalities: Municipality[];
}

/** A chamber of the Maine Legislature: 151 House districts, 35 Senate. */
export type Chamber = "house" | "senate";

/** Which geographic unit the map draws. */
export type MapLevel = "town" | "county" | Chamber;

/** One town's part of a district, and the share of its residents living there. */
export interface DistrictTown {
  geoid: string;
  population: number;
  share: number;
}

export interface District {
  /** "H007" or "S030": never a five-digit GEOID, which would read as a county. */
  id: string;
  number: number;
  name: string;
  population: number;
  /** Most residents first. A town split between districts appears in each. */
  towns: DistrictTown[];
}

export interface DistrictsResponse {
  vintage: string;
  source: string;
  chambers: Record<Chamber, District[]>;
}

export interface County {
  geoid: string;
  name: string;
  full_name: string;
  land_area_m2: number;
  water_area_m2: number;
  latitude: number;
  longitude: number;
}

/** Which question the news map answers. */
export type NewsView = "about" | "published";

/** The news map's views: the two counts, plus the desert categories. */
export type NewsMapView = NewsView | "deserts";

export type DesertCategoryId =
  | "covered"
  | "thin"
  | "civic_desert"
  | "news_desert"
  | "cant_tell"
  | "no_government"
  | "tribal";

export interface DesertCategory {
  id: DesertCategoryId;
  label: string;
  description: string;
  on_scale: boolean;
  places: number;
  population: number | null;
}

export interface DesertPlace {
  category: DesertCategoryId;
  /** Why the index cannot see the place, where that decided its category. */
  blind: "county" | "paper" | null;
  stories: number;
  civic: number;
  population: number | null;
}

export interface NewsDeserts {
  window: NewsWindow | null;
  days: number;
  provisional: boolean;
  full_window_days: number;
  rule: { civic_topics: string[]; covered_minimum: number; civic_per_30_days: number };
  categories: DesertCategory[];
  places: Record<string, DesertPlace>;
  /** County GEOID to the share (percent) of residents living in a desert. */
  county_values: Record<string, number>;
  county_breaks: number[];
  /** Per chamber, the same share for each district; absent where no town can be seen. */
  district_values?: Record<Chamber, Record<string, number>>;
  blind_counties: string[];
  headline: {
    desert_population: number | null;
    organized_population: number | null;
    share: number | null;
  };
  population_source: string | null;
  caveat: string;
}

export interface NewsWindow {
  start: string;
  end: string;
  days: number;
}

/**
 * Days within the window to count stories from, inclusive, as YYYY-MM-DD.
 * A null bound is open: from a day on, or up to one. Both null is the window.
 */
export interface NewsPeriod {
  start: string | null;
  end: string | null;
}

export interface NewsCoverage {
  view: NewsView;
  include_mentioned: boolean;
  window: NewsWindow | null;
  period?: NewsPeriod | null;
  town_values: Record<string, number>;
  county_values: Record<string, number>;
  breaks: number[];
  county_breaks: number[];
  /** Absent from a server older than the district view. */
  district_values?: Record<Chamber, Record<string, number>>;
  district_breaks?: Record<Chamber, number[]>;
  caveat: string;
}

export interface NewsStory {
  group_id: string;
  title: string;
  url: string;
  published_at: string;
  outlets: string[];
  copies: number;
  role: "primary" | "mentioned" | null;
  evidence: string | null;
  scope: string | null;
  input_basis: "full_text" | "full_text_truncated" | "headline_only" | null;
  /** Main topic id; null until the story has been classified. */
  topic: string | null;
  also_topics: string[];
}

export interface NewsStories {
  geoid: string;
  view: NewsView;
  total: number;
  stories: NewsStory[];
}

/** One Monday-to-Sunday week of the window, the first and last cut to it. */
export interface TrendWeek {
  start: string;
  end: string;
  /** How many of the week's days the window holds. */
  days: number;
  partial: boolean;
  stories: number;
}

/** The latest full weeks against as many full weeks before them. */
export interface TrendChange {
  /** "too_short": not enough full weeks yet; "too_few": too few stories to say. */
  status: "ok" | "too_short" | "too_few";
  weeks: number;
  recent: number | null;
  before: number | null;
  /** Null when there is nothing to compare against. */
  percent: number | null;
  /** The gap is no bigger than chance would give at this many stories. */
  steady: boolean | null;
}

/** Stories a week across the whole window, for one place or all of Maine. */
export interface NewsTrend {
  geoid: string | null;
  view: NewsView;
  include_mentioned: boolean;
  window: NewsWindow | null;
  total: number;
  weeks: TrendWeek[];
  change: TrendChange;
}

/** One group of the window's stories, by what they are about. */
export interface StoryBreakdownRow {
  id: "on_map" | "mentioned" | "no_place" | "national" | "outside" | "untagged";
  label: string;
  note: string;
  stories: number;
}

export interface NewsSummary {
  window: NewsWindow | null;
  /** The days the counts and breakdown cover, when narrower than the window. */
  period?: NewsPeriod | null;
  ingested_at: string | null;
  counts: {
    stories: number;
    outlets: number;
    text: Record<string, number>;
    groups: number;
    merged_copies: number;
    geotag_runs: Record<string, number>;
    geotag_cost_usd: number;
    tagged_places: number;
    topic_runs: Record<string, number>;
  };
  outlets: Record<string, number>;
  /** Every distinct story in exactly one group; only "on_map" is mapped. */
  breakdown?: StoryBreakdownRow[];
  uncatalogued_outlets: string[];
  unverified_home_towns: string[];
  top_unresolved_places: [string, number][];
  topics: { id: string; label: string; short: string }[];
  caveat: string;
}

/** A place picked on the map. */
export interface SelectedPlace {
  geoid: string;
  name: string;
  level: MapLevel;
}

/** What a story is about, as Claude scoped it. "unknown" when untagged. */
export type StoryScope = "local" | "regional" | "statewide" | "national" | "not_maine" | "unknown";

export interface NetworkOutlet {
  id: string;
  domain: string;
  home_town: string | null;
  /** The home town's county-subdivision GEOID, when it resolves in Maine. */
  home_geoid: string | null;
  home_county: string | null;
  reach: "statewide" | "local";
  verified: boolean;
  stories: number;
  tagged_stories: number;
}

export interface NetworkPlace {
  id: string;
  geoid: string;
  name: string;
  kind: "town" | "county";
  county_geoid: string;
  county: string;
  muni_type: MuniType | "county";
  stories: number;
}

export interface NetworkLink {
  source: string;
  target: string;
  role: "primary" | "mentioned";
  scope: StoryScope;
  /** The story's main topic id, or "unclassified". */
  topic: string;
  stories: number;
  /** The stories themselves, as indexes into NetworkData.story_ids. */
  groups?: number[];
}

/** Stories an outlet published about a county, counted once per story. */
export interface NetworkCountyLink {
  source: string;
  county_geoid: string;
  role: "primary" | "mentioned";
  scope: StoryScope;
  topic: string;
  stories: number;
  groups?: number[];
}

/** One topic, with its story count split by scope so scope filters stay exact. */
export interface NetworkTopic {
  id: string;
  label: string;
  /** A two-word form of the label, for column headers. */
  short: string;
  covers: string;
  stories: number;
  by_scope: Partial<Record<StoryScope, number>>;
}

/** Stories an outlet published with this main topic and scope, counted once each. */
export interface NetworkOutletTopic {
  source: string;
  topic: string;
  scope: StoryScope;
  stories: number;
}

export interface NetworkData {
  window: NewsWindow | null;
  /** The days the graph was built from, when narrower than the window. */
  period?: NewsPeriod | null;
  outlets: NetworkOutlet[];
  places: NetworkPlace[];
  links: NetworkLink[];
  county_links: NetworkCountyLink[];
  topics: NetworkTopic[];
  outlet_topics: NetworkOutletTopic[];
  /** Story group ids; links refer to stories by index into this list. */
  story_ids?: string[];
  /** Per story, its outlets as indexes into `outlets`, first publisher first. */
  story_outlets?: number[][];
  breakdown?: StoryBreakdownRow[];
  tagged_groups: number;
  total_groups: number;
  caveat: string;
}
