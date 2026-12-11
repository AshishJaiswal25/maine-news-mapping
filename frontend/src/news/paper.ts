/**
 * A town's week laid out as a newspaper front page: which week, which story
 * leads, and which sections the rest fall under.
 *
 * Kept apart from the component so the rules are testable in Node:
 *
 * - Weeks run Monday to Sunday, like the trend chart's, with the first and
 *   last cut to the window. A page opens on the latest full week.
 * - The page holds the stories tagged with the town as their main subject.
 *   Stories that only mention it are kept aside for a footnote.
 * - The lead is the newest story on the civic topics the desert rule counts
 *   (local government, schools). Without one, it is the newest story from the
 *   week's busiest section. Ties go to the story more outlets ran, then to the
 *   fuller headline.
 * - The civic sections always appear, empty or not, so a missing civic story
 *   shows as a gap on the page. Other sections appear only when they have
 *   stories; the index lists them all.
 */

import type { NewsStory, NewsWindow } from "../api/types";

export interface PaperWeek {
  start: string;
  end: string;
  /** Cut short by the window's first or last day. */
  partial: boolean;
}

export interface PaperSection {
  id: string;
  label: string;
  /** The section's stories, newest first, the lead left out. */
  stories: NewsStory[];
  /** Every story in the section this week, the lead included. */
  total: number;
  civic: boolean;
}

export interface FrontPage {
  lead: NewsStory | null;
  /** In page order: the civic sections first, always, then any with stories. */
  sections: PaperSection[];
  /** Every section, in page order, with its count, for the "Inside" line. */
  index: { id: string; label: string; count: number; civic: boolean }[];
  /** Stories with the town as their main subject. */
  main: NewsStory[];
  /** Stories that only mention the town, for the footnote. */
  mentioned: NewsStory[];
  newsrooms: number;
}

/** The newspaper order of the topic sections after the civic ones. */
export const SECTION_ORDER = [
  "public_safety",
  "health",
  "economy",
  "environment",
  "transportation",
  "community_services",
  "community_life",
  "sports",
  "other",
] as const;

const DAY_MS = 86_400_000;

function dayNumber(iso: string): number {
  return Date.UTC(Number(iso.slice(0, 4)), Number(iso.slice(5, 7)) - 1, Number(iso.slice(8, 10)));
}

function isoDay(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

/** The window's Monday-to-Sunday weeks, oldest first, the first and last cut to it. */
export function paperWeeks(window: Pick<NewsWindow, "start" | "end">): PaperWeek[] {
  const first = dayNumber(window.start);
  const last = dayNumber(window.end);
  if (Number.isNaN(first) || Number.isNaN(last) || last < first) return [];
  const sinceMonday = (new Date(first).getUTCDay() + 6) % 7;
  const weeks: PaperWeek[] = [];
  for (let monday = first - sinceMonday * DAY_MS; monday <= last; monday += 7 * DAY_MS) {
    const sunday = monday + 6 * DAY_MS;
    const start = Math.max(monday, first);
    const end = Math.min(sunday, last);
    weeks.push({ start: isoDay(start), end: isoDay(end), partial: start !== monday || end !== sunday });
  }
  return weeks;
}

/**
 * The week a page opens on: the one holding ``day`` when that is in the
 * window, otherwise the latest full week, otherwise the latest week.
 */
export function openingWeek(weeks: PaperWeek[], day: string | null = null): number {
  if (day !== null) {
    const holding = weeks.findIndex((week) => week.start <= day && day <= week.end);
    if (holding >= 0) return holding;
  }
  for (let i = weeks.length - 1; i >= 0; i -= 1) if (!weeks[i].partial) return i;
  return weeks.length - 1;
}

/**
 * The topic names, for a page drawn before the server's own list arrives (the
 * server's list wins once it does). Mirrors src/prompts/topic_prompts.py.
 */
export const FALLBACK_TOPICS: readonly { id: string; short: string }[] = [
  { id: "public_safety", short: "Public safety" },
  { id: "health", short: "Health" },
  { id: "education", short: "Schools" },
  { id: "transportation", short: "Transport" },
  { id: "economy", short: "Jobs & housing" },
  { id: "environment", short: "Environment" },
  { id: "community_services", short: "Services & events" },
  { id: "government", short: "Government" },
  { id: "sports", short: "Sports & rec" },
  { id: "community_life", short: "Community life" },
  { id: "other", short: "Other" },
];

/** A story's day as the server dates it: its canonical copy's, as listed. */
const storyDay = (story: NewsStory) => story.published_at.slice(0, 10);

/** The stories dated inside a week, by the same rule as the server's date filter. */
export function storiesInWeek(
  stories: readonly NewsStory[],
  week: Pick<PaperWeek, "start" | "end">,
): NewsStory[] {
  return stories.filter((story) => {
    const day = storyDay(story);
    return week.start <= day && day <= week.end;
  });
}

/**
 * Whether one request for the whole window holds all of a week's stories.
 * The server lists them newest first and stops at its limit, so when it
 * stopped short of ``total``, only the weeks after the oldest day it reached
 * are complete; that day itself may have been cut partway.
 */
export function windowHoldsWeek(
  fetched: readonly NewsStory[],
  total: number,
  week: Pick<PaperWeek, "start">,
): boolean {
  if (fetched.length >= total) return true;
  const oldest = fetched.reduce((min, story) => (storyDay(story) < min ? storyDay(story) : min), "9999-12-31");
  return week.start > oldest;
}

/** Newest first; on the same day, the story more outlets ran, then the fuller headline. */
export function byNewsValue(a: NewsStory, b: NewsStory): number {
  return (
    storyDay(b).localeCompare(storyDay(a)) ||
    b.outlets.length - a.outlets.length ||
    b.title.length - a.title.length
  );
}

const topicOf = (story: NewsStory) => story.topic ?? "other";

export function pickLead(main: NewsStory[], civicTopics: readonly string[]): NewsStory | null {
  if (main.length === 0) return null;
  const civic = main.filter((story) => civicTopics.includes(topicOf(story)));
  if (civic.length > 0) return [...civic].sort(byNewsValue)[0];
  const counts = new Map<string, number>();
  for (const story of main) counts.set(topicOf(story), (counts.get(topicOf(story)) ?? 0) + 1);
  const most = Math.max(...counts.values());
  // The busiest sections tie on count; their newest story then leads.
  const busiest = main.filter((story) => counts.get(topicOf(story)) === most);
  return [...busiest].sort(byNewsValue)[0];
}

export function buildFrontPage(
  stories: NewsStory[],
  topics: readonly { id: string; short: string }[],
  civicTopics: readonly string[],
): FrontPage {
  const main = stories.filter((story) => story.role !== "mentioned");
  const mentioned = stories.filter((story) => story.role === "mentioned").sort(byNewsValue);
  const lead = pickLead(main, civicTopics);

  const label = new Map(topics.map((topic) => [topic.id, topic.short]));
  const newspaperOrder: readonly string[] = SECTION_ORDER;
  const order = [
    ...civicTopics,
    ...newspaperOrder.filter((id) => !civicTopics.includes(id) && label.has(id)),
    // Any topic the server names that this order does not know yet.
    ...topics.map((topic) => topic.id).filter((id) => !civicTopics.includes(id) && !newspaperOrder.includes(id)),
  ];
  const byTopic = new Map<string, NewsStory[]>();
  for (const story of main) {
    const id = topicOf(story);
    if (!order.includes(id)) order.push(id);
    byTopic.set(id, [...(byTopic.get(id) ?? []), story]);
  }

  const index = order.map((id) => ({
    id,
    label: label.get(id) ?? id,
    count: byTopic.get(id)?.length ?? 0,
    civic: civicTopics.includes(id),
  }));
  const sections: PaperSection[] = [];
  for (const entry of index) {
    const all = byTopic.get(entry.id) ?? [];
    const rest = all.filter((story) => story !== lead).sort(byNewsValue);
    // A section whose only story leads the page has nothing left to show.
    if (rest.length === 0 && !(entry.civic && all.length === 0)) continue;
    sections.push({ id: entry.id, label: entry.label, stories: rest, total: all.length, civic: entry.civic });
  }

  const newsrooms = new Set(main.flatMap((story) => story.outlets)).size;
  return { lead, sections, index, main, mentioned, newsrooms };
}
