import { LOOKAHEAD_DEFAULT, LOOKAHEAD_MAX } from "../contracts";

export const LOOKAHEAD_MIN = 3;
export const POLL_WAITING_MS = 120;
export const POLL_FILLING_MS = 400;
export const POLL_BACKOFF_BASE_MS = 250;
export const POLL_BACKOFF_MAX_MS = 4000;

/**
 * Paragraphs the server should keep rendered ahead of the current one. While one paragraph plays
 * (`avgAudioSeconds`) the server needs `avgRenderSeconds` per further paragraph, so the window must
 * hold ceil(render / audio) paragraphs plus a safety margin. Slower speech (longer audio) needs less.
 */
export function computeLookahead(avgRenderSeconds: number | null, avgAudioSeconds: number | null): number {
  if (!avgRenderSeconds || !avgAudioSeconds) return LOOKAHEAD_DEFAULT;
  const needed = Math.ceil(avgRenderSeconds / avgAudioSeconds) + 2;
  return Math.min(LOOKAHEAD_MAX, Math.max(LOOKAHEAD_MIN, needed));
}

/** Poll quickly while the paragraph we wait for is missing, calmly while the window fills. */
export function pollDelay(waitingForActive: boolean): number {
  return waitingForActive ? POLL_WAITING_MS : POLL_FILLING_MS;
}

/** Exponential back-off after consecutive failed polls: 250, 500, 1000, 2000, 4000 ms. */
export function backoffDelay(consecutiveFailures: number): number {
  return Math.min(POLL_BACKOFF_MAX_MS, POLL_BACKOFF_BASE_MS * 2 ** Math.max(0, consecutiveFailures - 1));
}
