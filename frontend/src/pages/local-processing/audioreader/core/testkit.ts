import type { Manifest, Span, TtsPrioritize, TtsRequestCreate } from "../contracts";
import { LocalServerError } from "../../local-server/api";
import type { Clip } from "./Clip";
import type { TtsClient, TtsElementStatus, TtsRequestStatus } from "./TtsClient";

export const SAMPLES_PER_WORD = 6000;

export class FakeClip implements Clip {
  currentTime = 0;
  onEnded: () => void = () => {};
  playing = false;
  disposed = false;
  plays = 0;
  playError: Error | null = null;

  async play() {
    if (this.playError) throw this.playError;
    this.playing = true;
    this.plays += 1;
  }
  pause() {
    this.playing = false;
  }
  seek(seconds: number) {
    this.currentTime = seconds;
  }
  dispose() {
    this.disposed = true;
    this.playing = false;
  }
  /** Simulates the browser reaching the end of the file. */
  finish() {
    this.playing = false;
    this.onEnded();
  }
}

/** In-memory stand-in for the server: `ready` ids are rendered; the window math mirrors the backend. */
export class FakeTtsClient implements TtsClient {
  ready = new Set<string>();
  failed = new Map<string, string>();
  created: TtsRequestCreate[] = [];
  prioritized: TtsPrioritize[] = [];
  cancelled: string[] = [];
  statusCalls = 0;
  fetched: string[] = [];
  createError: Error | null = null;
  statusError: Error | null = null;
  autoReady = false;
  private ids: string[] = [];
  private focus = 0;
  private lookahead = 4;
  private nextRequest = 1;
  private requestId = "";
  avgRender: number | null = null;
  avgAudio: number | null = null;

  constructor(private readonly wordCounts: Record<string, number> = {}) {}

  private window(): number[] {
    const forward = Array.from(
      { length: Math.min(this.ids.length, this.focus + this.lookahead + 1) - this.focus },
      (_, i) => this.focus + i,
    );
    const behind = [this.focus - 1, this.focus - 2].filter((i) => i >= 0);
    return [...forward, ...behind];
  }

  snapshot(): TtsRequestStatus {
    const window = new Set(this.window());
    if (this.autoReady) for (const index of window) this.ready.add(this.ids[index]);
    const elements: TtsElementStatus[] = this.ids.map((id, index) => {
      const failure = this.failed.get(id);
      const isReady = this.ready.has(id);
      const words = this.wordCounts[id] ?? 2;
      const spans: Span[] = Array.from({ length: words }, (_, w) => ({
        element_id: id,
        word_index: w,
        start_sample: w * SAMPLES_PER_WORD,
        end_sample: (w + 1) * SAMPLES_PER_WORD,
      }));
      return {
        element_id: id,
        status: failure ? "failed" : isReady ? "ready" : "queued",
        duration_samples: isReady ? words * SAMPLES_PER_WORD : null,
        spans: isReady && window.has(index) ? spans : null,
        error: failure ?? null,
      };
    });
    const pending = [...window].some((i) => elements[i].status === "queued");
    return {
      request_id: this.requestId,
      status: pending ? "rendering" : "ready",
      avg_render_seconds: this.avgRender,
      avg_audio_seconds: this.avgAudio,
      elements,
    };
  }

  async createRequest(body: TtsRequestCreate) {
    if (this.createError) throw this.createError;
    this.created.push(body);
    this.ids = body.elements.map((e) => e.id);
    this.focus = this.ids.indexOf(body.start_element_id);
    this.lookahead = body.lookahead;
    this.requestId = `req_${this.nextRequest++}`;
    return this.snapshot();
  }
  async getStatus() {
    this.statusCalls += 1;
    if (this.statusError) throw this.statusError;
    return this.snapshot();
  }
  async prioritize(_: string, body: TtsPrioritize) {
    this.prioritized.push(body);
    this.focus = this.ids.indexOf(body.focus_element_id);
    this.lookahead = body.lookahead ?? this.lookahead;
    return this.snapshot();
  }
  async cancel(requestId: string) {
    this.cancelled.push(requestId);
  }
  async fetchAudio(_: string, elementId: string) {
    this.fetched.push(elementId);
    return new Blob([elementId]);
  }
}

export const httpError = (status: number, detail = "boom") => new LocalServerError(status, detail);

export function makeManifest(): Manifest {
  const el = (id: string, words: number) => ({
    id,
    type: "text" as const,
    bbox: [0, 0, 10, 10] as [number, number, number, number],
    text: "t",
    spoken_text: "t",
    words: Array.from({ length: words }, () => ({ text: "w", bbox: [0, 0, 1, 1] as [number, number, number, number] })),
  });
  return {
    schema_version: 1,
    document_id: "d1",
    title: "T",
    page_count: 2,
    pages: [
      { index: 0, width_pt: 1, height_pt: 1, elements: [el("el_001", 3), el("el_002", 0)] },
      { index: 1, width_pt: 1, height_pt: 1, elements: [el("el_003", 2)] },
    ],
  };
}
