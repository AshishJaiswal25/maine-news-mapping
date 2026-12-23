/**
 * The conversation's memory: what is sent back with each question, and what
 * is kept in the browser so a refresh does not lose it.
 */

import type { HistoryTurn } from "../api/types";
import type { Turn } from "./Message";

/** AskRequest caps history at 20 turns; trimming here keeps long sessions valid. */
export const HISTORY_LIMIT = 20;
/** The fetches the server reads per earlier answer. */
const FETCHES_PER_TURN = 8;

/**
 * Earlier turns as the API takes them. Each answer carries the fetches it ran,
 * so "what about Lubec?" can see which lookup it follows. A failed answer is
 * sent empty, and the server drops it with its question.
 */
export function historyFor(turns: Turn[]): HistoryTurn[] {
  return turns.slice(-HISTORY_LIMIT).map((turn) => {
    const fetches = turn.answer?.fetches
      .slice(0, FETCHES_PER_TURN)
      .map((record) => ({ fetch: record.fetch, arguments: record.arguments }));
    const content = contentOf(turn);
    return fetches && fetches.length > 0
      ? { role: turn.role, content, fetches }
      : { role: turn.role, content };
  });
}

/**
 * A turn's words as the model should remember them. General knowledge keeps
 * its label, so a follow-up never mistakes it for something the data showed.
 */
function contentOf(turn: Turn): string {
  const general = turn.answer?.general_knowledge?.trim();
  if (!general) return turn.text;
  return [turn.text.trim(), `(General knowledge, not from the project's data) ${general}`]
    .filter(Boolean)
    .join("\n\n");
}

const STORAGE_KEY = "mnem.ask.conversation.v1";
/** Turns kept across a refresh. Answers carry their maps, so this is bounded. */
const SAVED_TURNS = 30;
/** After a week a saved conversation is set aside: the data under it has moved on. */
const SAVED_FOR_MS = 7 * 24 * 3600 * 1000;

interface Saved {
  savedAt: number;
  turns: Turn[];
}

/** The conversation saved in this browser, or none. Never throws. */
export function loadTurns(now = Date.now(), storage: Storage | null = safeStorage()): Turn[] {
  try {
    const raw = storage?.getItem(STORAGE_KEY);
    if (!raw) return [];
    const saved = JSON.parse(raw) as Saved;
    if (!Array.isArray(saved.turns) || now - saved.savedAt > SAVED_FOR_MS) return [];
    const turns = saved.turns.filter(
      (turn) => typeof turn?.id === "string" && (turn.role === "user" || turn.role === "assistant"),
    );
    // A question still waiting when the page closed was never answered.
    return turns.at(-1)?.role === "user" ? turns.slice(0, -1) : turns;
  } catch {
    return [];
  }
}

/**
 * Keeps the conversation in this browser. When storage is full, the oldest
 * exchanges are dropped until it fits, rather than losing the save entirely.
 */
export function saveTurns(
  turns: Turn[],
  now = Date.now(),
  storage: Storage | null = safeStorage(),
): void {
  if (!storage) return;
  if (turns.length === 0) {
    clearTurns(storage);
    return;
  }
  let kept = turns.slice(-SAVED_TURNS);
  while (kept.length > 0) {
    try {
      storage.setItem(STORAGE_KEY, JSON.stringify({ savedAt: now, turns: kept } satisfies Saved));
      return;
    } catch {
      kept = kept.slice(2);
    }
  }
  clearTurns(storage);
}

export function clearTurns(storage: Storage | null = safeStorage()): void {
  try {
    storage?.removeItem(STORAGE_KEY);
  } catch {
    // Storage switched off; nothing was saved to clear.
  }
}

/** localStorage, or null where the browser refuses it (private modes, policies). */
function safeStorage(): Storage | null {
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    return null;
  }
}
