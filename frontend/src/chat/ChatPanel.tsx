/**
 * The conversation.
 *
 * History is passed back to the API so follow-ups like "what about Lubec?"
 * resolve. AskRequest caps it at 20 turns, so this trims before sending rather
 * than letting a long session start failing validation.
 */

import { useEffect, useRef, useState } from "react";

import { ApiError, ask } from "../api/client";
import type { Answer, FocusPlace } from "../api/types";
import { EXAMPLE_QUESTIONS } from "../landing/Landing";
import { Message, type Turn } from "./Message";

const HISTORY_LIMIT = 20;

// Shown while a question is in flight. Named after what the agent is actually
// doing rather than generic filler, so a wait of several seconds tells the
// reader something instead of just passing time.
const WORKING_STATES = [
  "Reading the question",
  "Choosing a lookup",
  "Searching Maine outlets",
  "Checking what has been surveyed",
  "Reading the returned rows",
  "Writing the answer",
];
const WORKING_TICK_MS = 2200;

/** How close to the bottom still counts as "following along", in pixels. */
const FOLLOW_THRESHOLD = 120;

interface Props {
  turns: Turn[];
  onTurns: (turns: Turn[]) => void;
  onAnswer: (turn: Turn) => void;
  activeMapTurnId: string | null;
  onRestoreMap: (turn: Turn) => void;
  onFlyTo: (turn: Turn, place: FocusPlace) => void;
  /** A question to place in the box, from the front page. Never sent on its own. */
  seed?: { text: string; id: number } | null;
}

export function ChatPanel({
  turns,
  onTurns,
  onAnswer,
  activeMapTurnId,
  onRestoreMap,
  onFlyTo,
  seed,
}: Props) {
  const [draft, setDraft] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Filled, not sent: each question costs money, so the reader presses Ask.
  useEffect(() => {
    if (!seed) return;
    setDraft(seed.text);
    inputRef.current?.focus();
  }, [seed]);
  const [busy, setBusy] = useState(false);
  const [workingIndex, setWorkingIndex] = useState(0);
  const turnsRef = useRef<HTMLDivElement>(null);
  const following = useRef(true);

  // Whether the reader is at the bottom following along, or has scrolled up to
  // re-read something. Auto-scrolling someone who scrolled up is the single
  // most irritating thing a chat interface can do.
  function onScroll() {
    const list = turnsRef.current;
    if (!list) return;
    const distance = list.scrollHeight - list.scrollTop - list.clientHeight;
    following.current = distance < FOLLOW_THRESHOLD;
  }

  // Scroll the message list itself rather than calling scrollIntoView on a
  // sentinel. scrollIntoView walks up to the nearest scrollable ancestor, which
  // on a short viewport is the document: that pushes the header and the survey
  // banner off-screen, and the banner is the one thing that must stay visible.
  //
  // Runs on an interval rather than only on new turns, because text reveals
  // progressively and the list keeps growing after the turn is added.
  useEffect(() => {
    const timer = setInterval(() => {
      const list = turnsRef.current;
      if (!list || !following.current) return;
      list.scrollTop = list.scrollHeight;
    }, 120);
    return () => clearInterval(timer);
  }, []);

  // Any new question means the reader wants to see the answer.
  useEffect(() => {
    following.current = true;
  }, [turns.length]);

  useEffect(() => {
    if (!busy) {
      setWorkingIndex(0);
      return;
    }
    const timer = setInterval(
      () => setWorkingIndex((i) => Math.min(i + 1, WORKING_STATES.length - 1)),
      WORKING_TICK_MS,
    );
    return () => clearInterval(timer);
  }, [busy]);

  async function submit(question: string) {
    const trimmed = question.trim();
    if (trimmed.length < 3 || busy) return;

    const userTurn: Turn = { id: crypto.randomUUID(), role: "user", text: trimmed };
    const withQuestion = [...turns, userTurn];
    onTurns(withQuestion);
    setDraft("");
    setBusy(true);

    try {
      const answer: Answer = await ask({
        question: trimmed,
        history: turns
          .slice(-HISTORY_LIMIT)
          .map((turn) => ({ role: turn.role, content: turn.text })),
      });
      const assistantTurn: Turn = {
        id: crypto.randomUUID(),
        role: "assistant",
        text: answer.text,
        answer,
      };
      onTurns([...withQuestion, assistantTurn]);
      onAnswer(assistantTurn);
    } catch (exc) {
      const message =
        exc instanceof ApiError
          ? exc.message
          : "Could not reach the API. Is it running? `python main.py serve`";
      onTurns([
        ...withQuestion,
        { id: crypto.randomUUID(), role: "assistant", text: "", error: message },
      ]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="chat-panel">
      <header className="chat-header">
        <h1>Maine News Ecosystem Map</h1>
        <p>Ask about local news coverage across Maine's 529 municipalities.</p>
      </header>

      <div className="turns" ref={turnsRef} onScroll={onScroll}>
        {turns.map((turn) => (
          <Message
            key={turn.id}
            turn={turn}
            isActiveMap={turn.id === activeMapTurnId}
            onRestoreMap={onRestoreMap}
            onFlyTo={onFlyTo}
          />
        ))}

        {turns.length === 0 && !busy && (
          <div className="chat-examples">
            <p>Try one of these, or ask your own:</p>
            {EXAMPLE_QUESTIONS.map((question) => (
              <button
                key={question}
                type="button"
                onClick={() => {
                  setDraft(question);
                  inputRef.current?.focus();
                }}
              >
                {question}
              </button>
            ))}
          </div>
        )}

        {busy && (
          <div className="turn turn-assistant">
            <div className="bubble bubble-thinking">
              <span className="working-dots">
                <i />
                <i />
                <i />
              </span>
              {WORKING_STATES[workingIndex]}…
            </div>
          </div>
        )}
      </div>

      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          void submit(draft);
        }}
      >
        <textarea
          ref={inputRef}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void submit(draft);
            }
          }}
          placeholder="Ask a question about Maine's local news…"
          rows={2}
          disabled={busy}
        />
        <button type="submit" disabled={busy || draft.trim().length < 3}>
          Ask
        </button>
      </form>
    </section>
  );
}
