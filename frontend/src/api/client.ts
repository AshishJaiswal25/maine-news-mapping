/** Thin fetch wrapper over the read API. */

import type {
  Answer,
  AskRequest,
  County,
  MapLevel,
  MunicipalitiesResponse,
  NetworkData,
  NewsCoverage,
  NewsDeserts,
  NewsStories,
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

export async function ask(request: AskRequest): Promise<Answer> {
  const response = await fetch(`${BASE}/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  return (await unwrap(response)) as Answer;
}

export async function fetchMunicipalities(): Promise<MunicipalitiesResponse> {
  return (await unwrap(await fetch(`${BASE}/municipalities`))) as MunicipalitiesResponse;
}

export async function fetchCounties(): Promise<{ counties: County[] }> {
  return (await unwrap(await fetch(`${BASE}/counties`))) as { counties: County[] };
}

/** The boundary URL for a level, handed to the map SDK rather than parsed here. */
export function boundariesUrl(level: MapLevel = "town"): string {
  return level === "county" ? `${BASE}/boundaries/county` : `${BASE}/boundaries`;
}

export async function fetchNewsSummary(): Promise<NewsSummary> {
  return (await unwrap(await fetch(`${BASE}/news/summary`))) as NewsSummary;
}

export async function fetchNewsCoverage(
  view: NewsView,
  includeMentioned: boolean,
): Promise<NewsCoverage> {
  const params = new URLSearchParams({ view, include_mentioned: String(includeMentioned) });
  return (await unwrap(await fetch(`${BASE}/news/coverage?${params}`))) as NewsCoverage;
}

export async function fetchNewsStories(
  geoid: string,
  view: NewsView,
  includeMentioned: boolean,
  limit = 200,
  allScopes = false,
): Promise<NewsStories> {
  const params = new URLSearchParams({
    geoid,
    view,
    include_mentioned: String(includeMentioned),
    limit: String(limit),
    all_scopes: String(allScopes),
  });
  return (await unwrap(await fetch(`${BASE}/news/stories?${params}`))) as NewsStories;
}

export async function fetchNewsDeserts(): Promise<NewsDeserts> {
  return (await unwrap(await fetch(`${BASE}/news/deserts`))) as NewsDeserts;
}

export async function fetchNewsNetwork(): Promise<NetworkData> {
  return (await unwrap(await fetch(`${BASE}/news/network`))) as NetworkData;
}
