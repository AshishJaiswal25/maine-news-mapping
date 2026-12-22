/**
 * Progressive text reveal.
 *
 * The answer arrives complete - the model finishes both its calls before the
 * API responds - so this is a reveal animation, not true streaming. It exists
 * because a paragraph that appears all at once reads as a wall, while the same
 * paragraph arriving word by word is read as it lands.
 *
 * Deliberately word-by-word rather than character-by-character. Characters look
 * like a typewriter gimmick and are slower to read; words track how someone
 * actually reads prose.
 *
 * Reveals once per message. A message already seen renders complete, so
 * restoring an earlier map or re-rendering on any state change does not replay
 * the animation.
 */

import { useEffect, useRef, useState } from "react";

/** Words per tick and tick length, tuned to read as brisk rather than slow. */
const WORDS_PER_TICK = 3;
const TICK_MS = 28;

// Ids whose reveal has run to completion. Marked on completion, never on
// start: StrictMode mounts every component twice in development, so marking at
// the start would let the first mount claim the id and the second - the one the
// user actually sees - skip the animation entirely.
const revealedAlready = new Set<string>();

/** Messages restored from an earlier visit were read then; they render whole. */
export function markRevealed(ids: Iterable<string>): void {
  for (const id of ids) revealedAlready.add(id);
}

export function useReveal(id: string, text: string, enabled: boolean): [string, boolean] {
  // A message already revealed renders whole, immediately.
  const shouldAnimate = enabled && !revealedAlready.has(id);
  const [wordCount, setWordCount] = useState(() => (shouldAnimate ? 0 : Infinity));
  const words = useRef<string[]>(text.split(/(\s+)/));

  useEffect(() => {
    words.current = text.split(/(\s+)/);
  }, [text]);

  useEffect(() => {
    if (!shouldAnimate) return;

    const total = words.current.length;
    let revealed = 0;
    const timer = setInterval(() => {
      revealed += WORDS_PER_TICK * 2; // tokens alternate word, whitespace
      setWordCount(revealed);
      if (revealed >= total) {
        revealedAlready.add(id);
        clearInterval(timer);
      }
    }, TICK_MS);

    return () => clearInterval(timer);
  }, [id, shouldAnimate]);

  if (wordCount === Infinity) return [text, false];

  const shown = words.current.slice(0, wordCount).join("");
  return [shown, shown.length < text.length];
}
