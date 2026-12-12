/** Mirrors the "audioreader-tts" processor of the local server (docs/contracts.md). */
import type { JobStatusResponse } from "../../local-server/types";
import type { ElementType } from "./manifest";

export const SAMPLE_RATE = 24_000;
export const LOOKAHEAD_DEFAULT = 4;
export const LOOKAHEAD_MAX = 32;

export type TtsState = "queued" | "rendering" | "ready" | "failed";

export interface TtsElement {
  id: string;
  type: ElementType;
  spoken_text: string;
}

/** Params of the "audioreader-tts" create job. `elements` is the whole document in reading order. */
export interface TtsRequestCreate {
  document_id: string;
  voice: string;
  speed: number;
  start_element_id: string;
  lookahead: number;
  elements: TtsElement[];
}

/** Params of PATCH /v1/jobs/{id}: the current location moved. */
export interface TtsPrioritize {
  focus_element_id: string;
  lookahead?: number;
}

export interface Span {
  element_id: string;
  /** Index into PageElement.words; null => whole element. */
  word_index: number | null;
  /** Relative to the start of the element's own audio file, end exclusive. */
  start_sample: number;
  end_sample: number;
}

/** One entry of `parts`: one per element. */
export interface TtsPart {
  id: string;
  status: TtsState;
  duration_samples?: number;
  /** Present for ready elements inside the prioritized window only. */
  spans?: Span[];
  error?: string;
}

export interface TtsJobMeta {
  voice: string;
  speed: number;
  sample_rate: number;
  focus_element_id: string;
  lookahead: number;
  avg_render_seconds: number | null;
  avg_audio_seconds: number | null;
}

/** Status of an "audioreader-tts" job: pending|processing|completed|failed is the prioritized window. */
export type TtsJob = Omit<JobStatusResponse, "meta" | "parts"> & { meta: TtsJobMeta; parts: TtsPart[] };
