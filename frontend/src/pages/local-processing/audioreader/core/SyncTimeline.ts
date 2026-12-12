import type { Span } from "../contracts";

export interface Resolved {
  elementId: string;
  wordIndex: number | null;
}

/** Spans of one paragraph file (sample offsets relative to its start), ordered by start_sample. */
export class SyncTimeline {
  private spans: Span[] = [];

  append(chunk: { spans: Span[] }): void {
    for (const s of chunk.spans) this.spans.push(s);
  }

  /**
   * Span with the greatest start <= played. In a gap the previous span stays active
   * (gap rule), so this is also the "keep previous" answer. null before the first span.
   */
  resolve(playedSample: number): Resolved | null {
    const spans = this.spans;
    let lo = 0;
    let hi = spans.length - 1;
    let found = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (spans[mid].start_sample <= playedSample) {
        found = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    if (found < 0) return null;
    return { elementId: spans[found].element_id, wordIndex: spans[found].word_index };
  }
}
