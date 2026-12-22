/** Thin fetch wrapper over the read API. */

import type {
  Answer,
  AskRequest,
  AskStep,
  County,
  DistrictsResponse,
  MapLevel,
  MunicipalitiesResponse,
  NetworkData,
  NewsCoverage,
  NewsDeserts,
  NewsPeriod,
  NewsStories,
  NewsTrend,
  NewsSummary,
  NewsView,
} from "./types";

const BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function unwrap(response: Response): Promise<unknown> {
  if (response.ok) return response.json();

  // FastAPI puts the useful text in `detail`, and several of ours name the
  // remedy ("run python main.py geo fetch"). Surfacing the raw status instead
  // would throw that away.
  let detail = `Request failed (${response.status})`;
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") detail = body.detail;
  } catch {
    // Non-JSON error body; the status-only message stands.
  }
  throw new ApiError(detail, response.status);
}

/** The message an ApiError carries when the server gave no reason. */
const BARE_STATUS = /^Request failed \(\d+\)$/;

/**
 * Words for a failed request: the server's own when it explained itself, and
 * plain ones when it never answered or failed without saying why, which on
 * the hosted site usually means it was asleep or restarting.
 */
export function describeFailure(exc: unknown): string {
  if (exc instanceof ApiError && !(exc.status >= 500 && BARE_STATUS.test(exc.message))) {
    return exc.message;
  }
  return "The map's server didn't answer. It may be starting up; try again in a minute.";
}

/**
 * A request tried again when the server never answered or failed with a 5xx,
 * as a waking or restarting server does, waiting a little longer each time.
 * Anything the server refused on purpose (a 4xx) fails at once.
 */
export async function retrying<T>(
  request: () => Promise<T>,
  { tries = 3, delayMs = 3000 }: { tries?: number; delayMs?: number } = {},
): Promise<T> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await request();
    } catch (exc) {
      const passing = !(exc instanceof ApiError) || exc.status >= 500;
      if (!passing || attempt >= tries) throw exc;
      await new Promise((resolve) => setTimeout(resolve, delayMs * attempt));
    }
  }
}

export async function ask(request: AskRequest): Promise<Answer> {
  const response = await fetch(`${BASE}/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  return (await unwrap(response)) as Answer;
}

export interface SseEvent {
  event: string;
  data: string;
}

/**
 * Reads server-sent events out of a growing buffer. Returns the complete
 * events and whatever trails the last blank line, to prepend to the next chunk.
 * Comment lines (the server's keep-alives) carry nothing and are dropped.
 */
export function parseSse(buffer: string): { events: SseEvent[]; rest: string } {
  const blocks = buffer.replace(/\r\n/g, "\n").split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: SseEvent[] = [];
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
    }
    if (data.length > 0) events.push({ event, data: data.join("\n") });
  }
  return { events, rest };
}

/**
 * Asks a question and reports what the agent does while it answers. Steps
 * arrive through `onStep` as each fetch starts; the promise settles with the
 * answer, or fails with an ApiError carrying the server's reason.
 */
export async function askStream(
  request: AskRequest,
  onStep: (step: AskStep) => void,
): Promise<{ answer: Answer; cached: boolean }> {
  const response = await fetch(`${BASE}/ask/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(request),
  });
  // A refusal before any work (disabled, rate-limited) is a plain HTTP error.
  if (!response.ok || !response.body) {
    await unwrap(response);
    throw new ApiError("The answer could not be read.", response.status);
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    const { events, rest } = parseSse(buffer + value);
    buffer = rest;
    for (const { event, data } of events) {
      const payload = JSON.parse(data);
      if (event === "step") onStep(payload as AskStep);
      else if (event === "answer") {
        void reader.cancel();
        return payload as { answer: Answer; cached: boolean };
      } else if (event === "error") {
        void reader.cancel();
        throw new ApiError(String(payload.detail), Number(payload.status) || 502);
      }
    }
  }
  // The connection closed without an answer: a restart or a dropped network.
  throw new ApiError("The connection closed before the answer arrived.", 502);
}

export async function fetchMunicipalities(): Promise<MunicipalitiesResponse> {
  return (await unwrap(await fetch(`${BASE}/municipalities`))) as MunicipalitiesResponse;
}

export async function fetchCounties(): Promise<{ counties: County[] }> {
  return (await unwrap(await fetch(`${BASE}/counties`))) as { counties: County[] };
}

/** The boundary URL for a level, handed to the map SDK rather than parsed here. */
export function boundariesUrl(level: MapLevel = "town"): string {
  return level === "town" ? `${BASE}/boundaries` : `${BASE}/boundaries/${level}`;
}

export async function fetchDistricts(): Promise<DistrictsResponse> {
  return (await unwrap(await fetch(`${BASE}/districts`))) as DistrictsResponse;
}

/** A period's bounds as query parameters; an open bound is left out. */
function addPeriod(params: URLSearchParams, period: NewsPeriod | null): URLSearchParams {
  if (period?.start) params.set("start", period.start);
  if (period?.end) params.set("end", period.end);
  return params;
}

export async function fetchNewsSummary(period: NewsPeriod | null = null): Promise<NewsSummary> {
  const query = addPeriod(new URLSearchParams(), period).toString();
  return (await unwrap(await fetch(`${BASE}/news/summary${query ? `?${query}` : ""}`))) as NewsSummary;
}

export async function fetchNewsCoverage(
  view: NewsView,
  includeMentioned: boolean,
  period: NewsPeriod | null = null,
): Promise<NewsCoverage> {
  const params = addPeriod(
    new URLSearchParams({ view, include_mentioned: String(includeMentioned) }),
    period,
  );
  return (await unwrap(await fetch(`${BASE}/news/coverage?${params}`))) as NewsCoverage;
}

export async function fetchNewsStories(
  geoid: string,
  view: NewsView,
  includeMentioned: boolean,
  limit = 200,
  allScopes = false,
  period: NewsPeriod | null = null,
): Promise<NewsStories> {
  const params = addPeriod(
    new URLSearchParams({
      geoid,
      view,
      include_mentioned: String(includeMentioned),
      limit: String(limit),
      all_scopes: String(allScopes),
    }),
    period,
  );
  return (await unwrap(await fetch(`${BASE}/news/stories?${params}`))) as NewsStories;
}

/** Stories a week for a town, county or district, or all of Maine with no place. */
export async function fetchNewsTrend(
  geoid: string | null,
  view: NewsView,
  includeMentioned: boolean,
): Promise<NewsTrend> {
  const params = new URLSearchParams({ view, include_mentioned: String(includeMentioned) });
  if (geoid !== null) params.set("geoid", geoid);
  return (await unwrap(await fetch(`${BASE}/news/trend?${params}`))) as NewsTrend;
}

export async function fetchNewsDeserts(): Promise<NewsDeserts> {
  return (await unwrap(await fetch(`${BASE}/news/deserts`))) as NewsDeserts;
}

export async function fetchNewsNetwork(period: NewsPeriod | null = null): Promise<NetworkData> {
  const query = addPeriod(new URLSearchParams(), period).toString();
  return (await unwrap(await fetch(`${BASE}/news/network${query ? `?${query}` : ""}`))) as NetworkData;
}
