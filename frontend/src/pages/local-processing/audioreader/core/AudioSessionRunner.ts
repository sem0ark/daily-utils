import { SAMPLE_RATE } from "../contracts";
import type { TtsRequestCreate } from "../contracts";
import { LocalServerError } from "../../local-server/api";
import type { ClipFactory, Clip } from "./Clip";
import type { DocumentStore } from "./DocumentStore";
import { backoffDelay, computeLookahead, pollDelay } from "./scheduling";
import { SyncTimeline } from "./SyncTimeline";
import type { TtsClient, TtsElementStatus, TtsRequestStatus } from "./TtsClient";

export const MAX_POLL_FAILURES = 5;
export const PREFETCH_AHEAD = 3;
export const PREFETCH_BEHIND = 2;
export const MAX_KEPT_CLIPS = 24;

export interface RunnerDeps {
  store: DocumentStore;
  client: TtsClient;
  createClip: ClipFactory;
  raf?: (cb: () => void) => number;
  caf?: (id: number) => void;
}

interface ActiveRequest {
  id: string;
  voice: string;
  speed: number;
}

const defaultRaf = (cb: () => void): number =>
  typeof requestAnimationFrame === "function" ? requestAnimationFrame(cb) : (setTimeout(cb, 16) as unknown as number);
const defaultCaf = (id: number): void => {
  if (typeof cancelAnimationFrame === "function") cancelAnimationFrame(id);
  else clearTimeout(id);
};

/**
 * Reads the document paragraph by paragraph: the server renders paragraph files into a cache, the runner polls
 * their status, downloads the ones near the current location into `<audio>` clips and hands over between them.
 * Finished clips stay in memory, so jumping back to a heard paragraph needs no request at all.
 */
export class AudioSessionRunner {
  private readonly store: DocumentStore;
  private readonly client: TtsClient;
  private readonly createClip: ClipFactory;
  private readonly raf: (cb: () => void) => number;
  private readonly caf: (id: number) => void;

  private request: ActiveRequest | null = null;
  /** Ids the open request knows; paragraphs converted later need a new request. */
  private requestIds = new Set<string>();
  private readonly unsubscribe: () => void;
  /** Bumped whenever the request is replaced or torn down; late async results compare against it. */
  private generation = 0;
  private orderedIds: string[] = [];
  private indexOf = new Map<string, number>();
  private clips = new Map<string, Clip>();
  private downloading = new Set<string>();
  private timelines = new Map<string, SyncTimeline>();
  private statuses = new Map<string, TtsElementStatus>();
  private lastStatus: TtsRequestStatus | null = null;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private pollFailures = 0;
  private rafId: number | null = null;
  private loopOn = false;
  private lastActiveId: string | null = null;
  private disposed = false;

  constructor(deps: RunnerDeps) {
    this.store = deps.store;
    this.client = deps.client;
    this.createClip = deps.createClip;
    this.raf = deps.raf ?? defaultRaf;
    this.caf = deps.caf ?? defaultCaf;
    this.unsubscribe = this.store.subscribe(() => this.resumeWhenConverted());
  }

  // ---- public API ----

  play(elementId?: string): void {
    if (this.disposed) return;
    const state = this.store.getSnapshot();
    if (!state.manifest) return;
    this.indexElements();
    const id = elementId ?? state.playback.activeElementId ?? this.orderedIds[0] ?? null;
    if (!id || !this.store.lookup(id)) return;
    this.store.setPlayback({ error: null });
    this.startFrom(id);
  }

  pause(): void {
    if (this.disposed || this.store.getSnapshot().playback.status !== "streaming") return;
    this.activeClip()?.pause();
    this.store.setPlayback({ status: "paused" });
  }

  resume(): void {
    if (this.disposed || this.store.getSnapshot().playback.status !== "paused") return;
    this.store.setPlayback({ status: "connecting" });
    this.playActive();
  }

  stop(): void {
    if (this.disposed) return;
    this.teardown();
    this.store.setPlayback({ status: "idle", activeWordIndex: null, error: null });
  }

  seekToElement(elementId: string): void {
    if (this.disposed || !this.store.lookup(elementId)) return;
    if (!this.sessionLive()) return this.play(elementId);
    this.startFrom(elementId);
  }

  setSpeed(speed: number): void {
    this.store.setPlayback({ speed });
    this.restartFromActive();
  }

  setVoice(voice: string): void {
    this.store.setPlayback({ voice });
    this.restartFromActive();
  }

  dispose(): void {
    if (this.disposed) return;
    this.teardown();
    this.unsubscribe();
    this.disposed = true;
  }

  // ---- session control ----

  private sessionLive(): boolean {
    const status = this.store.getSnapshot().playback.status;
    return status === "connecting" || status === "streaming" || status === "paused";
  }

  private restartFromActive(): void {
    if (!this.sessionLive()) return;
    const id = this.store.getSnapshot().playback.activeElementId;
    if (id) this.startFrom(id);
  }

  private indexElements(): void {
    this.orderedIds = this.store.orderedElementIds();
    this.indexOf = new Map(this.orderedIds.map((id, index) => [id, index]));
  }

  private requestMatchesPreferences(): boolean {
    const { voice, speed } = this.store.getSnapshot().playback;
    return this.request !== null && this.request.voice === voice && this.request.speed === speed;
  }

  /** Makes `elementId` the current paragraph and plays it as soon as its file is here. */
  private startFrom(elementId: string): void {
    this.activate(elementId);
    if (this.request && this.requestMatchesPreferences() && this.requestIds.has(elementId)) {
      this.focusServer(elementId);
      this.playActive();
    } else {
      void this.openRequest(elementId);
    }
    this.startLoop();
  }

  private activate(elementId: string): void {
    const previous = this.activeClip();
    previous?.pause();
    previous?.seek(0);
    this.store.setPlayback({ status: "connecting", activeElementId: elementId, activeWordIndex: null });
    this.applyActive(elementId, null);
  }

  private activeClip(): Clip | null {
    const id = this.store.getSnapshot().playback.activeElementId;
    return id ? (this.clips.get(id) ?? null) : null;
  }

  private async openRequest(elementId: string): Promise<void> {
    const generation = this.dropRequest();
    const { voice, speed } = this.store.getSnapshot().playback;
    try {
      const status = await this.client.createRequest(this.buildRequest(elementId, voice, speed));
      if (generation !== this.generation || this.disposed) {
        void this.client.cancel(status.request_id).catch(() => undefined);
        return;
      }
      this.request = { id: status.request_id, voice, speed };
      this.requestIds = new Set(status.elements.map((element) => element.element_id));
      this.ingest(status);
    } catch (error) {
      if (generation !== this.generation || this.disposed) return;
      this.failWith(error);
    }
  }

  private buildRequest(startElementId: string, voice: string, speed: number): TtsRequestCreate {
    const manifest = this.store.getSnapshot().manifest;
    const elements = (manifest?.pages ?? []).flatMap((page) =>
      page.elements.map((element) => ({ id: element.id, type: element.type, spoken_text: element.spoken_text })),
    );
    return {
      document_id: this.store.getSnapshot().documentId ?? "",
      voice,
      speed,
      start_element_id: startElementId,
      lookahead: this.currentLookahead(),
      elements,
    };
  }

  /** Forgets the current request (the server cache keeps the files); returns the new generation. */
  private dropRequest(): number {
    this.generation += 1;
    this.clearPoll();
    if (this.request) void this.client.cancel(this.request.id).catch(() => undefined);
    this.request = null;
    this.requestIds = new Set();
    for (const clip of this.clips.values()) clip.dispose();
    this.clips.clear();
    this.downloading.clear();
    this.timelines.clear();
    this.statuses.clear();
    this.pollFailures = 0;
    return this.generation;
  }

  private teardown(): void {
    this.dropRequest();
    this.stopLoop();
    this.lastStatus = null;
    this.lastActiveId = null;
  }

  private failWith(error: unknown): void {
    if (error instanceof LocalServerError) {
      const unavailable = error.status === 0 || error.status === 503;
      this.fail(unavailable ? "Speech service unavailable" : error.detail, true);
    } else {
      this.fail(error instanceof Error ? error.message : String(error), true);
    }
  }

  private fail(message: string, retryable: boolean): void {
    this.teardown();
    this.store.setPlayback({ status: "error", error: { message, retryable } });
  }

  // ---- server state ----

  private currentLookahead(): number {
    return computeLookahead(this.lastStatus?.avg_render_seconds ?? null, this.lastStatus?.avg_audio_seconds ?? null);
  }

  /** Tells the server where we are; fire and forget, the answer is a fresh status. */
  private focusServer(elementId: string): void {
    const request = this.request;
    if (!request) return;
    const generation = this.generation;
    this.client
      .prioritize(request.id, { focus_element_id: elementId, lookahead: this.currentLookahead() })
      .then((status) => {
        if (generation === this.generation) this.ingest(status);
      })
      .catch((error: unknown) => {
        if (generation === this.generation) this.onPollError(error);
      });
  }

  private ingest(status: TtsRequestStatus): void {
    this.lastStatus = status;
    this.pollFailures = 0;
    for (const element of status.elements) {
      this.statuses.set(element.element_id, element);
      if (element.spans && !this.timelines.has(element.element_id)) {
        const timeline = new SyncTimeline();
        timeline.append({ spans: element.spans });
        this.timelines.set(element.element_id, timeline);
      }
    }
    if (this.activeFailed()) return;
    this.prefetch();
    this.playActive();
    this.schedulePoll(status);
  }

  private activeFailed(): boolean {
    const id = this.store.getSnapshot().playback.activeElementId;
    const element = id ? this.statuses.get(id) : undefined;
    if (!element || element.status !== "failed") return false;
    this.fail(element.error ?? "Speech synthesis failed", true);
    return true;
  }

  private schedulePoll(status: TtsRequestStatus): void {
    this.clearPoll();
    if (status.status === "ready" || !this.sessionLive()) return;
    this.pollTimer = setTimeout(() => void this.pollOnce(), pollDelay(!this.activeHasClip()));
  }

  private activeHasClip(): boolean {
    const id = this.store.getSnapshot().playback.activeElementId;
    return !!id && this.clips.has(id);
  }

  private clearPoll(): void {
    if (this.pollTimer !== null) clearTimeout(this.pollTimer);
    this.pollTimer = null;
  }

  private async pollOnce(): Promise<void> {
    const request = this.request;
    if (!request) return;
    const generation = this.generation;
    try {
      const status = await this.client.getStatus(request.id);
      if (generation === this.generation) this.ingest(status);
    } catch (error) {
      if (generation === this.generation) this.onPollError(error);
    }
  }

  private onPollError(error: unknown): void {
    if (error instanceof LocalServerError && error.status === 404) {
      // The server forgot the request (restart): open a fresh one from where we are.
      const id = this.store.getSnapshot().playback.activeElementId;
      if (id) void this.openRequest(id);
      return;
    }
    this.pollFailures += 1;
    if (this.pollFailures >= MAX_POLL_FAILURES) return this.fail("connection lost", true);
    this.clearPoll();
    this.pollTimer = setTimeout(() => void this.pollOnce(), backoffDelay(this.pollFailures));
  }

  // ---- downloads ----

  private prefetch(): void {
    const request = this.request;
    const activeId = this.store.getSnapshot().playback.activeElementId;
    const activeIndex = activeId ? this.indexOf.get(activeId) : undefined;
    if (!request || activeIndex === undefined) return;
    const from = Math.max(0, activeIndex - PREFETCH_BEHIND);
    const to = Math.min(this.orderedIds.length - 1, activeIndex + PREFETCH_AHEAD);
    const order = [activeIndex, ...range(activeIndex + 1, to), ...rangeDescending(activeIndex - 1, from)];
    for (const index of order) this.download(request, this.orderedIds[index]);
  }

  private download(request: ActiveRequest, elementId: string): void {
    const status = this.statuses.get(elementId);
    const ready = status?.status === "ready" && this.timelines.has(elementId);
    if (!ready || this.clips.has(elementId) || this.downloading.has(elementId)) return;
    const generation = this.generation;
    this.downloading.add(elementId);
    this.client
      .fetchAudio(request.id, elementId)
      .then((audio) => {
        if (generation !== this.generation) return;
        this.downloading.delete(elementId);
        this.keepClip(elementId, audio);
        this.playActive();
      })
      .catch(() => {
        if (generation !== this.generation) return;
        this.downloading.delete(elementId);
        if (elementId === this.store.getSnapshot().playback.activeElementId) this.fail("audio download failed", true);
      });
  }

  private keepClip(elementId: string, audio: Blob): void {
    const clip = this.createClip(audio);
    clip.onEnded = () => this.onClipEnded(elementId, clip);
    this.clips.set(elementId, clip);
    this.evictFarClips();
  }

  private evictFarClips(): void {
    const activeId = this.store.getSnapshot().playback.activeElementId;
    const activeIndex = (activeId ? this.indexOf.get(activeId) : undefined) ?? 0;
    const byDistance = [...this.clips.keys()].sort(
      (a, b) => Math.abs((this.indexOf.get(b) ?? 0) - activeIndex) - Math.abs((this.indexOf.get(a) ?? 0) - activeIndex),
    );
    while (this.clips.size > MAX_KEPT_CLIPS) {
      const farthest = byDistance.shift();
      if (!farthest || farthest === activeId) break;
      this.clips.get(farthest)?.dispose();
      this.clips.delete(farthest);
    }
  }

  // ---- playback ----

  /** Starts the active paragraph if it is waiting for audio and its file has arrived. */
  private playActive(): void {
    const playback = this.store.getSnapshot().playback;
    if (playback.status !== "connecting") return;
    const clip = this.activeClip();
    if (!clip) return;
    clip.play().then(
      () => undefined,
      (error: unknown) => this.onPlayRejected(clip, error),
    );
    this.store.setPlayback({ status: "streaming" });
  }

  /** A play() interrupted by our own pause()/dispose() (seek, pause, speed change) is not an error. */
  private onPlayRejected(clip: Clip, error: unknown): void {
    const interrupted = error instanceof Error && error.name === "AbortError";
    if (interrupted || this.disposed || this.activeClip() !== clip) return;
    this.fail("Playback was blocked by the browser. Press Retry.", true);
  }

  private onClipEnded(elementId: string, clip: Clip): void {
    if (this.disposed || this.clips.get(elementId) !== clip) return;
    if (this.store.getSnapshot().playback.activeElementId !== elementId) return;
    if (this.store.getSnapshot().playback.status !== "streaming") return;
    this.indexElements(); // pages may have been converted since playback began
    const next = this.orderedIds[(this.indexOf.get(elementId) ?? -1) + 1];
    if (!next) return this.hasUnconvertedPagesAfter(elementId) ? this.wait(elementId) : this.finish();
    clip.seek(0);
    if (!this.requestIds.has(next)) return this.startFrom(next); // newly converted: the request does not know it
    this.activate(next);
    this.playActive();
    this.focusServer(next);
  }

  private hasUnconvertedPagesAfter(elementId: string): boolean {
    const page = this.store.lookup(elementId)?.page ?? 0;
    return (this.store.getSnapshot().manifest?.pages ?? []).some((p) => p.index > page && p.pending);
  }

  /** The last converted paragraph is read: hold here until a later conversion job delivers more. */
  private wait(elementId: string): void {
    this.teardown();
    this.store.setPlayback({ status: "waiting", activeElementId: elementId, activeWordIndex: null });
  }

  private resumeWhenConverted(): void {
    if (this.disposed || this.store.getSnapshot().playback.status !== "waiting") return;
    const id = this.store.getSnapshot().playback.activeElementId;
    if (!id) return;
    this.indexElements();
    const next = this.orderedIds[(this.indexOf.get(id) ?? -1) + 1];
    if (next) this.play(next);
  }

  private finish(): void {
    this.teardown();
    this.store.setRead(new Set(this.orderedIds));
    this.store.setPlayback({ status: "ended", activeWordIndex: null });
  }

  // ---- highlight clock ----

  private startLoop(): void {
    if (this.loopOn) return;
    this.loopOn = true;
    const step = () => {
      if (!this.loopOn) return;
      this.rafId = null;
      this.updateClock();
      if (this.loopOn) this.rafId = this.raf(step);
    };
    this.rafId = this.raf(step);
  }

  private stopLoop(): void {
    this.loopOn = false;
    if (this.rafId !== null) this.caf(this.rafId);
    this.rafId = null;
  }

  private applyActive(elementId: string, wordIndex: number | null): void {
    const found = this.store.lookup(elementId);
    const word = found && wordIndex !== null && found.element.words[wordIndex] ? wordIndex : null;
    this.store.setPlayback({ activeElementId: elementId, activeWordIndex: word });
    if (elementId !== this.lastActiveId) {
      this.lastActiveId = elementId;
      const index = found ? found.indexInDocument : 0;
      this.store.setRead(new Set(this.orderedIds.slice(0, index)));
    }
  }

  private updateClock(): void {
    const playback = this.store.getSnapshot().playback;
    const id = playback.activeElementId;
    const clip = this.activeClip();
    if (!id || !clip || playback.status !== "streaming") return;
    const sample = Math.round(clip.currentTime * SAMPLE_RATE);
    const hit = this.timelines.get(id)?.resolve(sample);
    this.applyActive(id, hit ? hit.wordIndex : null);
  }
}

function range(from: number, to: number): number[] {
  return from > to ? [] : Array.from({ length: to - from + 1 }, (_, offset) => from + offset);
}

function rangeDescending(from: number, to: number): number[] {
  return range(to, from).reverse();
}
