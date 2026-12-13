import type { Manifest, PageElement } from "../contracts";
import { loadDocumentState, saveDocumentState, type SavedDocumentState } from "./documentState";

export interface PlaybackState {
  /** `waiting`: read up to the last converted paragraph; continues when the next pages are converted. */
  status: "idle" | "connecting" | "streaming" | "paused" | "waiting" | "ended" | "error";
  activeElementId: string | null;
  activeWordIndex: number | null;
  speed: number;
  voice: string;
  error: { message: string; retryable: boolean } | null;
}
export interface ViewportState {
  zoom: number;
  fit: "width" | "page" | "custom";
  currentPage: number;
}
export interface DocumentState {
  documentId: string | null;
  manifest: Manifest | null;
  readElementIds: ReadonlySet<string>;
  playback: PlaybackState;
  viewport: ViewportState;
}
export interface ElementLookup {
  page: number;
  element: PageElement;
  indexInDocument: number;
}

const EMPTY_READ: ReadonlySet<string> = new Set();

function logStore(action: string, details: Record<string, unknown>): void {
  console.debug(`[AudioreaderStore] ${action}`, details);
}

function stateSummary(state: DocumentState): Record<string, unknown> {
  return {
    documentId: state.documentId,
    pages: state.manifest?.pages.length ?? 0,
    readCount: state.readElementIds.size,
    playback: {
      status: state.playback.status,
      activeElementId: state.playback.activeElementId,
      activeWordIndex: state.playback.activeWordIndex,
      speed: state.playback.speed,
      voice: state.playback.voice,
      hasError: state.playback.error !== null,
    },
    viewport: state.viewport,
  };
}

function initialState(): DocumentState {
  return {
    documentId: null,
    manifest: null,
    readElementIds: EMPTY_READ,
    playback: {
      status: "idle",
      activeElementId: null,
      activeWordIndex: null,
      speed: 1,
      voice: "",
      error: null,
    },
    viewport: { zoom: 1, fit: "width", currentPage: 0 },
  };
}

function shallowPatch<T extends object>(current: T, patch: Partial<T>): T {
  const keys = Object.keys(patch) as (keyof T)[];
  const changed = keys.some((k) => {
    const next = patch[k];
    if (next === undefined) return false;
    const prev = current[k];
    if (prev === next) return false;
    // `error` is an object: compare by value so repeated identical errors keep the snapshot.
    if (typeof prev === "object" && prev && typeof next === "object" && next) {
      return JSON.stringify(prev) !== JSON.stringify(next);
    }
    return true;
  });
  return changed ? { ...current, ...patch } : current;
}

function sameSet(a: ReadonlySet<string>, b: ReadonlySet<string>): boolean {
  if (a === b) return true;
  if (a.size !== b.size) return false;
  for (const v of a) if (!b.has(v)) return false;
  return true;
}

/** External store (useSyncExternalStore compatible): immutable snapshots, unchanged slices keep identity. */
export class DocumentStore {
  private state: DocumentState = initialState();
  private listeners = new Set<() => void>();
  private index = new Map<string, ElementLookup>();
  private pendingActiveElementId: string | null = null;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): DocumentState => this.state;

  private buildIndex(manifest: Manifest): Map<string, ElementLookup> {
    const index = new Map<string, ElementLookup>();
    let n = 0;
    for (const page of manifest.pages) {
      for (const element of page.elements) {
        index.set(element.id, { page: page.index, element, indexInDocument: n++ });
      }
    }
    return index;
  }

  /** A later conversion job added pages: swap the manifest, keep playback, read marks and viewport. */
  setManifest(manifest: Manifest): void {
    logStore("setManifest", { documentId: manifest.document_id, pages: manifest.pages.length });
    if (this.state.documentId !== manifest.document_id && this.state.documentId !== null) {
      throw new Error("setManifest: another document is loaded");
    }
    this.index = this.buildIndex(manifest);
    const activeElementId =
      this.state.playback.activeElementId ??
      (this.pendingActiveElementId && this.index.has(this.pendingActiveElementId) ? this.pendingActiveElementId : null);
    if (activeElementId && this.index.has(activeElementId)) this.pendingActiveElementId = null;
    const playback =
      activeElementId === this.state.playback.activeElementId
        ? this.state.playback
        : { ...this.state.playback, activeElementId };
    this.commit(
      {
        ...this.state,
        documentId: manifest.document_id,
        manifest,
        playback,
      },
      "setManifest",
    );
  }

  load(documentId: string, manifest: Manifest): void {
    logStore("load", {
      documentId,
      pages: manifest.pages.length,
      replacingDocument: this.state.documentId !== documentId,
    });
    this.index = this.buildIndex(manifest);
    const fresh = initialState();
    const saved =
      this.state.documentId === documentId
        ? {
            activeElementId: this.state.playback.activeElementId,
            readElementIds: [...this.state.readElementIds],
            speed: this.state.playback.speed,
            voice: this.state.playback.voice,
            viewport: this.state.viewport,
          }
        : loadDocumentState(documentId);
    const validIds = new Set(this.index.keys());
    const readElementIds = new Set(saved.readElementIds.filter((id) => validIds.has(id)));
    const activeElementId = saved.activeElementId && validIds.has(saved.activeElementId) ? saved.activeElementId : null;
    this.pendingActiveElementId = saved.activeElementId && !activeElementId ? saved.activeElementId : null;
    this.commit(
      {
        ...fresh,
        documentId,
        manifest,
        readElementIds,
        playback: { ...fresh.playback, activeElementId, speed: saved.speed, voice: saved.voice },
        viewport: saved.viewport,
      },
      "load",
    );
    this.persist();
  }

  setViewport(patch: Partial<ViewportState>): void {
    logStore("setViewport", { patch });
    const viewport = shallowPatch(this.state.viewport, patch);
    if (viewport !== this.state.viewport) {
      this.commit({ ...this.state, viewport }, "setViewport");
      this.persist();
    }
  }

  setPlayback(patch: Partial<PlaybackState>): void {
    logStore("setPlayback", {
      ...patch,
      error: patch.error ? { message: patch.error.message, retryable: patch.error.retryable } : patch.error,
    });
    // `null` is a meaningful value for several fields, so only `undefined` is skipped.
    const playback = shallowPatch(this.state.playback, patch);
    if (playback !== this.state.playback) {
      this.commit({ ...this.state, playback }, "setPlayback");
      this.persist();
    }
  }

  setRead(ids: ReadonlySet<string>): void {
    logStore("setRead", { count: ids.size });
    if (sameSet(this.state.readElementIds, ids)) return;
    this.commit({ ...this.state, readElementIds: ids }, "setRead");
    this.persist();
  }

  lookup(elementId: string): ElementLookup | null {
    return this.index.get(elementId) ?? null;
  }

  /** Element ids in document (reading) order. */
  orderedElementIds(): string[] {
    return [...this.index.keys()];
  }

  private commit(next: DocumentState, action: string): void {
    logStore("state", { action, ...stateSummary(next) });
    this.state = next;
    for (const l of [...this.listeners]) l();
  }

  private persist(): void {
    if (!this.state.documentId) return;
    const { playback, viewport, readElementIds } = this.state;
    const saved: SavedDocumentState = {
      activeElementId: playback.activeElementId,
      readElementIds: [...readElementIds],
      speed: playback.speed,
      voice: playback.voice,
      viewport,
    };
    saveDocumentState(this.state.documentId, saved);
  }
}
