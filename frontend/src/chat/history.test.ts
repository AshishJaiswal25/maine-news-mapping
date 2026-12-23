import { describe, expect, it } from "vitest";

import type { Answer } from "../api/types";
import { HISTORY_LIMIT, historyFor, loadTurns, saveTurns } from "./history";
import type { Turn } from "./Message";

/** An in-memory Storage, optionally refusing writes above a size. */
function memoryStorage(maxChars = Infinity): Storage {
  const items = new Map<string, string>();
  return {
    get length() {
      return items.size;
    },
    clear: () => items.clear(),
    getItem: (key) => items.get(key) ?? null,
    key: (index) => [...items.keys()][index] ?? null,
    removeItem: (key) => void items.delete(key),
    setItem: (key, value) => {
      if (value.length > maxChars) throw new DOMException("full", "QuotaExceededError");
      items.set(key, value);
    },
  };
}

const answer = {
  text: "Four stories.",
  fetches: [{ fetch: "news_stories", arguments: { place: "Machias" }, row_count: 4, note: null }],
} as unknown as Answer;

function exchange(n: number): Turn[] {
  return [
    { id: `q${n}`, role: "user", text: `question ${n}` },
    { id: `a${n}`, role: "assistant", text: `answer ${n}`, answer },
  ];
}

describe("the history sent with a question", () => {
  it("carries each answer's fetches, without their counts or notes", () => {
    expect(historyFor(exchange(1))).toEqual([
      { role: "user", content: "question 1" },
      {
        role: "assistant",
        content: "answer 1",
        fetches: [{ fetch: "news_stories", arguments: { place: "Machias" } }],
      },
    ]);
  });

  it("keeps general knowledge labelled, so a follow-up never takes it for data", () => {
    const general = {
      ...answer,
      fetches: [],
      text: "",
      general_knowledge: "Augusta is the capital of Maine.",
    } as Answer;
    const [, sent] = historyFor([
      { id: "q", role: "user", text: "What is Maine's capital?" },
      { id: "a", role: "assistant", text: "", answer: general },
    ]);
    expect(sent.content).toBe(
      "(General knowledge, not from the project's data) Augusta is the capital of Maine.",
    );
  });

  it("is trimmed to what the API accepts", () => {
    const turns = Array.from({ length: 15 }, (_, i) => exchange(i)).flat();
    const history = historyFor(turns);
    expect(history).toHaveLength(HISTORY_LIMIT);
    expect(history.at(-1)?.content).toBe("answer 14");
  });
});

describe("the conversation kept across a refresh", () => {
  it("comes back as it was saved", () => {
    const storage = memoryStorage();
    saveTurns(exchange(1), 1000, storage);
    expect(loadTurns(2000, storage)).toEqual(exchange(1));
  });

  it("leaves out a question that was still waiting when the page closed", () => {
    const storage = memoryStorage();
    saveTurns([...exchange(1), { id: "q2", role: "user", text: "question 2" }], 1000, storage);
    expect(loadTurns(2000, storage).map((t) => t.id)).toEqual(["q1", "a1"]);
  });

  it("is set aside after a week", () => {
    const storage = memoryStorage();
    saveTurns(exchange(1), 0, storage);
    expect(loadTurns(8 * 24 * 3600 * 1000, storage)).toEqual([]);
  });

  it("drops the oldest exchanges when storage is full, rather than everything", () => {
    const one = JSON.stringify({ savedAt: 0, turns: exchange(1) }).length;
    const storage = memoryStorage(one + 10);
    saveTurns([...exchange(1), ...exchange(2)], 0, storage);
    expect(loadTurns(0, storage).map((t) => t.id)).toEqual(["q2", "a2"]);
  });

  it("survives a corrupt save", () => {
    const storage = memoryStorage();
    storage.setItem("mnem.ask.conversation.v1", "{not json");
    expect(loadTurns(0, storage)).toEqual([]);
  });
});
