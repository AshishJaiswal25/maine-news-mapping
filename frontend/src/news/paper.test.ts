import { describe, expect, it } from "vitest";

import type { NewsStory } from "../api/types";
import {
  buildFrontPage,
  openingWeek,
  paperWeeks,
  pickLead,
  storiesInWeek,
  windowHoldsWeek,
} from "./paper";

const TOPICS = [
  { id: "public_safety", short: "Public safety" },
  { id: "health", short: "Health" },
  { id: "education", short: "Schools" },
  { id: "economy", short: "Jobs & housing" },
  { id: "government", short: "Government" },
  { id: "sports", short: "Sports & rec" },
  { id: "other", short: "Other" },
];
const CIVIC = ["government", "education"];

let next = 0;
function story(overrides: Partial<NewsStory>): NewsStory {
  next += 1;
  return {
    group_id: `g${next}`,
    title: `Story ${next}`,
    url: `https://example.org/${next}`,
    published_at: "2026-12-01T09:00:00+00:00",
    outlets: ["example.org"],
    copies: 1,
    role: "primary",
    evidence: null,
    scope: "local",
    input_basis: "full_text",
    topic: "public_safety",
    also_topics: [],
    ...overrides,
  };
}

describe("the weeks a front page can show", () => {
  // Sep 30, 2026 is a Wednesday and Dec 9 a Wednesday.
  const weeks = paperWeeks({ start: "2026-09-30", end: "2026-12-09" });

  it("runs Monday to Sunday, the first and last cut to the window", () => {
    expect(weeks[0]).toEqual({ start: "2026-09-30", end: "2026-10-04", partial: true });
    expect(weeks[1]).toEqual({ start: "2026-10-05", end: "2026-10-11", partial: false });
    expect(weeks.at(-1)).toEqual({ start: "2026-12-07", end: "2026-12-09", partial: true });
    expect(weeks).toHaveLength(11);
  });

  it("opens on the latest full week, or on the week a link names", () => {
    expect(weeks[openingWeek(weeks)]).toEqual({ start: "2026-11-30", end: "2026-12-06", partial: false });
    expect(weeks[openingWeek(weeks, "2026-10-07")].start).toBe("2026-10-05");
    expect(weeks[openingWeek(weeks, "2026-12-08")].start).toBe("2026-12-07");
    // A day outside the window falls back to the latest full week.
    expect(weeks[openingWeek(weeks, "2025-01-01")].start).toBe("2026-11-30");
  });

  it("opens on the only week when no week is full yet", () => {
    const young = paperWeeks({ start: "2026-09-30", end: "2026-10-02" });
    expect(young).toEqual([{ start: "2026-09-30", end: "2026-10-02", partial: true }]);
    expect(openingWeek(young)).toBe(0);
  });
});

describe("choosing the lead", () => {
  it("leads with the newest civic story", () => {
    const council = story({ topic: "government", published_at: "2026-12-01T10:00:00Z" });
    const court = story({ topic: "government", published_at: "2026-12-02T10:00:00Z" });
    const crash = story({ topic: "public_safety", published_at: "2026-12-05T10:00:00Z" });
    expect(pickLead([council, court, crash], CIVIC)).toBe(court);
  });

  it("without a civic story, leads from the busiest section, then the fuller headline", () => {
    const short = story({ title: "Fire GOFUNDME", topic: "public_safety", published_at: "2026-11-30T08:00:00Z" });
    const full = story({ title: "Community rallies around family after deadly fire", topic: "public_safety", published_at: "2026-11-30T08:00:00Z" });
    const fest = story({ topic: "economy", published_at: "2026-12-03T08:00:00Z" });
    expect(pickLead([short, full, fest], CIVIC)).toBe(full);
  });

  it("prefers the story more outlets ran on the same day", () => {
    const one = story({ topic: "sports", title: "A much longer headline about the game", outlets: ["a.com"] });
    const two = story({ topic: "sports", title: "Short", outlets: ["a.com", "b.com"] });
    expect(pickLead([one, two], CIVIC)).toBe(two);
  });

  it("has no lead on an empty week", () => {
    expect(pickLead([], CIVIC)).toBeNull();
  });
});

describe("laying out the sections", () => {
  it("always shows the civic sections, so their absence is visible", () => {
    const page = buildFrontPage([story({ topic: "public_safety" }), story({ topic: "public_safety" })], TOPICS, CIVIC);
    expect(page.sections.map((s) => [s.id, s.total])).toEqual([
      ["government", 0],
      ["education", 0],
      ["public_safety", 2],
    ]);
    // The lead comes out of its section, which still counts it.
    expect(page.sections[2].stories).toHaveLength(1);
  });

  it("lists every section in the index, civic first, with its count", () => {
    const page = buildFrontPage([story({ topic: "sports" }), story({ topic: "government" })], TOPICS, CIVIC);
    expect(page.index.map((entry) => `${entry.label}:${entry.count}`)).toEqual([
      "Government:1",
      "Schools:0",
      "Public safety:0",
      "Health:0",
      "Jobs & housing:0",
      "Sports & rec:1",
      "Other:0",
    ]);
  });

  it("drops a section whose only story is the lead, rather than calling it empty", () => {
    const page = buildFrontPage([story({ topic: "government" }), story({ topic: "sports" })], TOPICS, CIVIC);
    expect(page.lead?.topic).toBe("government");
    // Government's one story leads the page, so its section would only repeat
    // it; Schools had none, so it stays as a visible gap.
    expect(page.sections.map((s) => [s.id, s.total])).toEqual([
      ["education", 0],
      ["sports", 1],
    ]);
  });

  it("keeps passing mentions out of the page, and files unsorted stories under Other", () => {
    const mention = story({ role: "mentioned", topic: "government" });
    const unsorted = story({ topic: null });
    const page = buildFrontPage([mention, unsorted], TOPICS, CIVIC);
    expect(page.mentioned).toEqual([mention]);
    expect(page.main).toEqual([unsorted]);
    expect(page.lead).toBe(unsorted);
    expect(page.index.find((entry) => entry.id === "government")?.count).toBe(0);
  });

  it("counts each newsroom once", () => {
    const page = buildFrontPage(
      [story({ outlets: ["a.com", "b.com"] }), story({ outlets: ["b.com"] }), story({ outlets: ["c.com"] })],
      TOPICS,
      CIVIC,
    );
    expect(page.newsrooms).toBe(3);
  });
});

describe("one request for the whole window", () => {
  const week = { start: "2026-11-30", end: "2026-12-06" };
  const on = (day: string) => story({ published_at: `${day}T15:00:00+00:00` });

  it("splits into weeks by each story's listed day, both ends included", () => {
    const stories = [on("2026-11-29"), on("2026-11-30"), on("2026-12-03"), on("2026-12-06"), on("2026-12-07")];
    expect(storiesInWeek(stories, week).map((s) => s.published_at.slice(0, 10))).toEqual([
      "2026-11-30",
      "2026-12-03",
      "2026-12-06",
    ]);
  });

  it("holds every week when nothing was cut", () => {
    expect(windowHoldsWeek([on("2026-12-05")], 1, { start: "2026-09-28" })).toBe(true);
  });

  it("when cut at the limit, holds only the weeks after the oldest day reached", () => {
    // Newest first, cut partway through Nov 25: that day and earlier may be missing stories.
    const fetched = [on("2026-12-08"), on("2026-12-01"), on("2026-11-25")];
    expect(windowHoldsWeek(fetched, 40, { start: "2026-11-30" })).toBe(true);
    expect(windowHoldsWeek(fetched, 40, { start: "2026-11-23" })).toBe(false);
    expect(windowHoldsWeek(fetched, 40, { start: "2026-11-25" })).toBe(false);
  });
});
