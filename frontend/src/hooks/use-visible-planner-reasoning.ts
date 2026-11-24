// Decides when the planner agent's reasoning shows and for how long: after 8
// seconds without a new activity line, under the newest line, for 4 to 8
// seconds, long enough to read. ProcessingView shows what it returns.

import { useEffect, useRef, useState } from 'react';
import type { RunEvent } from '@/lib/types/task-result';

// reasoning only shows when no new activity line appeared for this long
const QUIET_MS_BEFORE_REASONING = 8000;
// once visible, reasoning stays long enough to read, by its number of words
const READING_MS_PER_WORD = 300;
const MIN_READING_MS = 4000;
const MAX_READING_MS = 8000;
const CHECK_EVERY_MS = 500;

export interface VisibleReasoning {
  text: string;
  // the activity line it appeared under, so it stays below that line
  afterLine: string | undefined;
  hideAfter: number;
}

function computeReadingMs(text: string): number {
  const wantedMs = text.split(/\s+/).length * READING_MS_PER_WORD;
  return Math.min(MAX_READING_MS, Math.max(MIN_READING_MS, wantedMs));
}

// only reasoning newer than the latest tool call can appear, so the
// reasoning behind a tool call never shows up under that same tool call
export function useVisiblePlannerReasoning(
  events: RunEvent[],
  activityLines: string[]
): VisibleReasoning | null {
  const [reasoning, setReasoning] = useState<VisibleReasoning | null>(null);
  const linesKey = activityLines.join('\n');
  const lastLine = activityLines.at(-1);
  const lastLineChange = useRef({ linesKey, changedAt: 0 });

  useEffect(() => {
    if (
      lastLineChange.current.changedAt === 0 ||
      lastLineChange.current.linesKey !== linesKey
    ) {
      lastLineChange.current = { linesKey, changedAt: Date.now() };
    }
    const timer = setInterval(() => {
      const now = Date.now();
      const newestEvent = events.at(-1);
      setReasoning((current) => {
        if (current && now < current.hideAfter) return current;
        if (current && current.afterLine !== lastLine) return null;
        const quietFor = now - lastLineChange.current.changedAt;
        if (
          newestEvent?.type === 'planner_reasoning' &&
          newestEvent.data.text !== current?.text &&
          quietFor >= QUIET_MS_BEFORE_REASONING
        ) {
          return {
            text: newestEvent.data.text,
            afterLine: lastLine,
            hideAfter: now + computeReadingMs(newestEvent.data.text),
          };
        }
        return current;
      });
    }, CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [events, linesKey, lastLine]);

  return reasoning;
}
