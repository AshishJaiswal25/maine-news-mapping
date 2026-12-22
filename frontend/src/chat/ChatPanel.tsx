/**
 * The conversation.
 *
 * History is passed back to the API so follow-ups like "what about Lubec?"
 * resolve, each earlier answer with the fetches it ran (see ./history).
 *
 * While a question is in flight, the agent's own steps stream in and are
 * listed as they happen: "Comparing Bangor and Lewiston", then "Writing the
 * answer". Each comes from a fetch that actually started, so the wait says
 * what is being looked up rather than passing time.
 */

import { useEffect, useRef, useState } from "react";

import { ApiError, ask, askStream } from "../api/client";
import type { Answer, AskRequest, FocusPlace } from "../api/types";
import { EXAMPLE_QUESTIONS } from "../landing/Landing";
import { historyFor } from "./history";
import { Message, type Turn } from "./Message";

/** Shown until the agent's first step arrives: it is reading and choosing. */
const FIRST_STEP = "Reading the question";

/**
 * The streamed answer, or the plain one from a server that predates the
 * stream. That server also predates fetches in the history, so they are left
 * off for it.
 */
async function answerFor(request: AskRequest, onStep: (label: string) => void): Promise<Answer> {
  try {
    return (await askStream(request, (step) => onStep(step.label))).answer;
  } catch (exc) {
    if (!(exc instanceof ApiError) || (exc.status !== 404 && exc.status !== 405)) throw exc;
    const history = request.history.map(({ role, content }) => ({ role, content }));
    return ask({ ...request, history });
  }
}

/** How close to the bottom still counts as "following along", in pixels. */
const FOLLOW_THRESHOLD = 120;

interface Props {
  turns: Turn[];
  onTurns: (turns: Turn[]) => void;
  onAnswer: (turn: Turn) => void;
  activeMapTurnId: string | null;
  onRestoreMap: (turn: Turn) => void;
  onFlyTo: (turn: Turn, place: FocusPlace) => void;
  /** Clears the conversation, here and in this browser's saved copy. */
  onNewConversation: () => void;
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
  onNewConversation,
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
  // The agent's steps for the question in flight, in the order they began.
  const [steps, setSteps] = useState<string[]>([]);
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

  async function submit(question: string) {
    const trimmed = question.trim();
    if (trimmed.length < 3 || busy) return;

    const userTurn: Turn = { id: crypto.randomUUID(), role: "user", text: trimmed };
    const withQuestion = [...turns, userTurn];
    onTurns(withQuestion);
    setDraft("");
    setSteps([]);
    setBusy(true);

    try {
      const answer: Answer = await answerFor(
        { question: trimmed, history: historyFor(turns) },
        (label) => setSteps((current) => [...current, label]),
      );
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
        <div className="chat-header-row">
          <h1>Maine News Ecosystem Map</h1>
          {turns.length > 0 && (
            <button
              type="button"
              className="new-conversation"
              onClick={onNewConversation}
              disabled={busy}
              title="Start over: follow-up questions will no longer see this conversation"
            >
              New conversation
            </button>
          )}
        </div>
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
            <div className="bubble bubble-steps" aria-live="polite">
              <ol className="agent-steps">
                {[FIRST_STEP, ...steps].map((label, index, all) => {
                  const current = index === all.length - 1;
                  return (
                    <li key={index} className={current ? "is-current" : "is-done"}>
                      {current ? (
                        <span className="working-dots" aria-hidden="true">
                          <i />
                          <i />
                          <i />
                        </span>
                      ) : (
                        <span className="step-done" aria-hidden="true">
                          ✓
                        </span>
                      )}
                      {current ? `${label}…` : label}
                    </li>
                  );
                })}
              </ol>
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
