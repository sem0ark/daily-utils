import type { PageRange } from "../contracts";

/** Pages per conversion job. The server widens the last chunk so none is shorter than 10 pages. */
export const CHUNK_PAGES = 20;

const overlaps = (a: PageRange, b: PageRange) => a[0] < b[1] && b[0] < a[1];

export interface ChunkRequest {
  pageCount: number;
  /** Ranges that must not be requested again: converted, queued, running or given up on. */
  taken: readonly PageRange[];
  /** 0-based page the reader is looking at (0 when the document is not open). */
  focusPage: number;
}

/** The grid chunk `[20i, 20i + 20)` cut at the end of the document. */
export const chunkRange = (index: number, pageCount: number): PageRange => [
  index * CHUNK_PAGES,
  Math.min((index + 1) * CHUNK_PAGES, pageCount),
];

export const chunkIndexOf = (page: number) => Math.floor(page / CHUNK_PAGES);

/**
 * Which pages to convert next, or null when everything is taken. Chunks sit on a fixed grid, so
 * a request never splits a range another job already holds. The chunk under the reader comes
 * first, then the ones after it, then the ones before it.
 */
export function nextChunk({ pageCount, taken, focusPage }: ChunkRequest): PageRange | null {
  if (pageCount <= 0) return null;
  const chunks = Math.ceil(pageCount / CHUNK_PAGES);
  const free = (index: number) => {
    const range = chunkRange(index, pageCount);
    return !taken.some((t) => overlaps(t, range));
  };
  const focus = Math.min(chunks - 1, Math.max(0, chunkIndexOf(focusPage)));
  for (let offset = 0; offset < chunks; offset++) {
    const index = (focus + offset) % chunks;
    if (free(index)) return chunkRange(index, pageCount);
  }
  return null;
}
