/** Job-level shapes of the "audioreader" ingest processor (docs/contracts.md). */
import type { JobStatusResponse } from "../../local-server/types";

export const AUDIOREADER_PROCESSOR = "audioreader";
export const AUDIOREADER_TTS_PROCESSOR = "audioreader-tts";

export const MANIFEST_FILE = "manifest.json";
export const SOURCE_FILE = "source.pdf";

export type IngestStage = "queued" | "rasterize" | "ocr" | "align" | "formulas" | "finalize";

/** Pages `[start, end)`, 0-based. */
export type PageRange = readonly [start: number, end: number];

export interface IngestMeta {
  /** The first job of a document names it: later jobs of the same document carry its id. */
  document_id: string;
  /** The pages this job converts (the server may widen the requested range). */
  pages: PageRange | null;
  title: string;
  stage: IngestStage | null;
  page_count: number | null;
  /** Password-protected PDF: stays encrypted on the server; the reader asks for the password. */
  encrypted: boolean;
}

/** One ingest job: it converts one page range of a document (`meta.document_id`). */
export type DocumentJob = Omit<JobStatusResponse, "meta"> & { meta: IngestMeta };
