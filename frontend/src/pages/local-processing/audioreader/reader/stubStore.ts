import type { Manifest, PageElement } from "../contracts";
import type { DocumentState, PlaybackState, ReaderRunner, ReaderStore, ViewportState } from "./types";

const initial = (): DocumentState => ({
  documentId: null,
  manifest: null,
  readElementIds: new Set(),
  playback: {
    status: "idle",
    activeElementId: null,
    activeWordIndex: null,
    speed: 1,
    voice: "",
    error: null,
  },
  viewport: { zoom: 1, fit: "width", currentPage: 1 },
});

/** Minimal DocumentStore implementation per contracts.md §6, used by tests and the `?mock=1` harness. */
export class StubDocumentStore implements ReaderStore {
  private state: DocumentState = initial();
  private listeners = new Set<() => void>();
  private index = new Map<string, { page: number; element: PageElement; indexInDocument: number }>();

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  getSnapshot = () => this.state;

  private set(patch: Partial<DocumentState>) {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((l) => l());
  }

  load(documentId: string, manifest: Manifest) {
    this.index.clear();
    let i = 0;
    manifest.pages.forEach((p) =>
      p.elements.forEach((element) => this.index.set(element.id, { page: p.index, element, indexInDocument: i++ })),
    );
    this.set({ documentId, manifest, readElementIds: new Set() });
  }
  setManifest(manifest: Manifest) {
    this.load(manifest.document_id, manifest);
  }
  setViewport(patch: Partial<ViewportState>) {
    this.set({ viewport: { ...this.state.viewport, ...patch } });
  }
  setPlayback(patch: Partial<PlaybackState>) {
    this.set({ playback: { ...this.state.playback, ...patch } });
  }
  setRead(ids: ReadonlySet<string>) {
    this.set({ readElementIds: ids });
  }
  lookup(elementId: string) {
    return this.index.get(elementId) ?? null;
  }
}

/** Fake runner that walks elements/words on a timer (dev harness) and records calls (tests). */
export class StubRunner implements ReaderRunner {
  calls: string[] = [];
  private timer: ReturnType<typeof setInterval> | null = null;
  private cursor = { el: 0, word: 0 };
  constructor(
    private store: ReaderStore,
    private tickMs = 0,
  ) {}

  private flat(): PageElement[] {
    return this.store.getSnapshot().manifest?.pages.flatMap((p) => p.elements) ?? [];
  }
  private emit() {
    const els = this.flat();
    const el = els[this.cursor.el];
    if (!el) return this.finish();
    this.store.setPlayback({
      status: "streaming",
      activeElementId: el.id,
      activeWordIndex: el.words.length ? this.cursor.word : null,
    });
    this.store.setRead(new Set(els.slice(0, this.cursor.el).map((e) => e.id)));
  }
  private finish() {
    this.stopTimer();
    this.store.setPlayback({ status: "ended" });
  }
  private stopTimer() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }
  private startTimer() {
    this.stopTimer();
    if (!this.tickMs) return;
    this.timer = setInterval(() => {
      const el = this.flat()[this.cursor.el];
      if (!el) return this.finish();
      if (el.words.length && this.cursor.word + 1 < el.words.length) this.cursor.word++;
      else this.cursor = { el: this.cursor.el + 1, word: 0 };
      this.emit();
    }, this.tickMs);
  }
  private goto(id: string) {
    const hit = this.store.lookup(id);
    this.cursor = { el: hit?.indexInDocument ?? 0, word: 0 };
    this.emit();
    this.startTimer();
  }

  play(elementId?: string) {
    this.calls.push(`play:${elementId ?? ""}`);
    this.goto(elementId ?? this.store.getSnapshot().playback.activeElementId ?? this.flat()[0]?.id ?? "");
  }
  pause() {
    this.calls.push("pause");
    this.stopTimer();
    this.store.setPlayback({ status: "paused" });
  }
  resume() {
    this.calls.push("resume");
    this.store.setPlayback({ status: "streaming" });
    this.startTimer();
  }
  stop() {
    this.calls.push("stop");
    this.stopTimer();
    this.store.setPlayback({ status: "idle", activeElementId: null, activeWordIndex: null });
  }
  seekToElement(elementId: string) {
    this.calls.push(`seek:${elementId}`);
    this.goto(elementId);
  }
  setSpeed(speed: number) {
    this.calls.push(`speed:${speed}`);
    this.store.setPlayback({ speed });
  }
  setVoice(voice: string) {
    this.calls.push(`voice:${voice}`);
    this.store.setPlayback({ voice });
  }
  dispose() {
    this.calls.push("dispose");
    this.stopTimer();
  }
}
