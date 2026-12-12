import type { ViewportState } from "./DocumentStore";

export interface SavedDocumentState {
  activeElementId: string | null;
  readElementIds: string[];
  speed: number;
  voice: string;
  viewport: ViewportState;
}

const STORAGE_KEY = "audioreader.document-state";

const defaults = (): SavedDocumentState => ({
  activeElementId: null,
  readElementIds: [],
  speed: 1,
  voice: "",
  viewport: { zoom: 1, fit: "width", currentPage: 1 },
});

export function loadDocumentState(documentId: string): SavedDocumentState {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return defaults();
  try {
    const all = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<string, unknown>;
    const saved = all[documentId];
    if (!saved || typeof saved !== "object") return defaults();
    const value = saved as Partial<SavedDocumentState>;
    const viewport = value.viewport && typeof value.viewport === "object" ? value.viewport : {};
    const savedViewport = viewport as Partial<ViewportState>;
    return {
      activeElementId: typeof value.activeElementId === "string" ? value.activeElementId : null,
      readElementIds: Array.isArray(value.readElementIds)
        ? value.readElementIds.filter((id): id is string => typeof id === "string")
        : [],
      speed: typeof value.speed === "number" ? value.speed : 1,
      voice: typeof value.voice === "string" ? value.voice : "",
      viewport: {
        zoom: typeof savedViewport.zoom === "number" ? savedViewport.zoom : 1,
        fit: savedViewport.fit === "custom" || savedViewport.fit === "page" ? savedViewport.fit : "width",
        currentPage: typeof savedViewport.currentPage === "number" ? savedViewport.currentPage : 1,
      },
    };
  } catch {
    return defaults();
  }
}

/** localStorage is synchronous; defer the write so scrolling and playback stay responsive. */
export function saveDocumentState(documentId: string, state: SavedDocumentState): void {
  if (typeof window === "undefined") return;
  setTimeout(() => {
    try {
      const all = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<string, SavedDocumentState>;
      all[documentId] = state;
      localStorage.setItem(STORAGE_KEY, JSON.stringify(all));
    } catch {
      // Persistence is best effort when storage is unavailable or full.
    }
  }, 0);
}
