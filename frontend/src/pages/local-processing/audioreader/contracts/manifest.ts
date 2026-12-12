/** Mirrors backend/contracts.py (manifest section). Coordinates: 0..1000, origin top-left, y down. */
export const COORD_MAX = 1000;

export type BBox = [x0: number, y0: number, x1: number, y1: number];
export type ElementType = "text" | "header" | "table" | "formula";

export interface Word {
  text: string;
  bbox: BBox;
}

export interface PageElement {
  id: string;
  type: ElementType;
  bbox: BBox;
  text: string;
  /** Whitespace-split tokens map 1:1 to `words` when `words` is non-empty. */
  spoken_text: string;
  /** Empty => element-level highlight only. */
  words: Word[];
}

export interface Page {
  index: number;
  width_pt: number;
  height_pt: number;
  /** Reading order. */
  elements: PageElement[];
  /** Merged manifests only: no job has converted this page yet, so `elements` is empty. */
  pending?: boolean;
}

/** What one ingest job produced: the pages `[first_page, end_page)` of the document (0-based). */
export interface ManifestPart {
  schema_version: 1;
  document_id: string;
  title: string;
  /** Pages in the whole document. */
  page_count: number;
  first_page: number;
  end_page: number;
  /** `[width_pt, height_pt]` of every page of the document, converted or not. */
  page_sizes: [number, number][];
  pages: Page[];
}

/** The document as the reader sees it: every page, with `pending` ones not converted yet. */
export interface Manifest {
  schema_version: 1;
  document_id: string;
  title: string;
  page_count: number;
  pages: Page[];
}
