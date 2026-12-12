import { afterEach, describe, expect, it, vi } from "vitest";
import { loadDocumentState, saveDocumentState } from "./documentState";

const values = new Map<string, string>();

function installStorage(): void {
  vi.stubGlobal("window", {});
  vi.stubGlobal("localStorage", {
    clear: () => values.clear(),
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
  });
}

afterEach(() => {
  values.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("document reader state", () => {
  it("returns safe defaults when there is no saved state", () => {
    installStorage();

    expect(loadDocumentState("missing")).toEqual({
      activeElementId: null,
      readElementIds: [],
      speed: 1,
      voice: "",
      viewport: { zoom: 1, fit: "width", currentPage: 1 },
    });
  });

  it("ignores malformed and invalid saved values", () => {
    installStorage();
    values.set("audioreader.document-state", "not-json");
    expect(loadDocumentState("doc").activeElementId).toBeNull();

    values.set(
      "audioreader.document-state",
      JSON.stringify({
        doc: {
          activeElementId: 42,
          readElementIds: ["el_1", 2, null],
          speed: "fast",
          voice: 1,
          viewport: { zoom: "large", fit: "invalid", currentPage: "last" },
        },
      }),
    );
    expect(loadDocumentState("doc")).toEqual({
      activeElementId: null,
      readElementIds: ["el_1"],
      speed: 1,
      voice: "",
      viewport: { zoom: 1, fit: "width", currentPage: 1 },
    });
  });

  it("stores documents independently and defers the localStorage write", () => {
    installStorage();
    vi.useFakeTimers();
    const state = {
      activeElementId: "el_2",
      readElementIds: ["el_1"],
      speed: 1.5,
      voice: "af_heart",
      viewport: { zoom: 1.75, fit: "custom" as const, currentPage: 4 },
    };

    saveDocumentState("doc-a", state);
    expect(values.size).toBe(0);
    vi.runAllTimers();

    saveDocumentState("doc-b", { ...state, activeElementId: "el_9" });
    vi.runAllTimers();

    expect(loadDocumentState("doc-a")).toEqual(state);
    expect(loadDocumentState("doc-b")).toMatchObject({ activeElementId: "el_9" });
  });
});
