import { describe, expect, it, vi } from "vitest";
import { DocumentStore } from "./DocumentStore";
import { makeManifest } from "./testkit";

describe("DocumentStore", () => {
  it("restores document-specific reading state and saves it asynchronously", () => {
    vi.useFakeTimers();
    const values = new Map<string, string>();
    vi.stubGlobal("window", {});
    vi.stubGlobal("localStorage", {
      clear: () => values.clear(),
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => values.set(key, value),
    });
    localStorage.clear();
    const first = new DocumentStore();
    first.load("d1", makeManifest());
    first.setPlayback({ activeElementId: "el_002", speed: 1.5, voice: "af" });
    first.setRead(new Set(["el_001"]));
    first.setViewport({ currentPage: 2, zoom: 1.75, fit: "custom" });

    expect(localStorage.getItem("audioreader.document-state")).toBeNull();

    vi.runAllTimers();
    const restored = new DocumentStore();
    restored.load("d1", makeManifest());
    expect(restored.getSnapshot()).toMatchObject({
      playback: { activeElementId: "el_002", speed: 1.5, voice: "af", status: "idle" },
      viewport: { currentPage: 2, zoom: 1.75, fit: "custom" },
    });
    expect([...restored.getSnapshot().readElementIds]).toEqual(["el_001"]);

    const other = new DocumentStore();
    other.load("d2", makeManifest());
    expect(other.getSnapshot().playback.activeElementId).toBeNull();
    expect(other.getSnapshot().viewport.currentPage).toBe(1);
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("loads manifest and looks up elements", () => {
    const s = new DocumentStore();
    s.load("d1", makeManifest());
    expect(s.lookup("el_003")).toMatchObject({ page: 1, indexInDocument: 2 });
    expect(s.lookup("nope")).toBeNull();
    expect(s.orderedElementIds()).toEqual(["el_001", "el_002", "el_003"]);
    expect(s.getSnapshot().documentId).toBe("d1");
  });

  it("logs actions and committed state summaries", () => {
    const debug = vi.spyOn(console, "debug").mockImplementation(() => undefined);
    const s = new DocumentStore();

    s.load("d1", makeManifest());
    s.setPlayback({ status: "streaming", activeElementId: "el_001" });
    s.setViewport({ currentPage: 2 });
    s.setRead(new Set(["el_001"]));

    expect(debug.mock.calls.map(([message]) => message)).toEqual([
      "[AudioreaderStore] load",
      "[AudioreaderStore] state",
      "[AudioreaderStore] setPlayback",
      "[AudioreaderStore] state",
      "[AudioreaderStore] setViewport",
      "[AudioreaderStore] state",
      "[AudioreaderStore] setRead",
      "[AudioreaderStore] state",
    ]);
    expect(debug.mock.calls[1]?.[1]).toMatchObject({
      action: "load",
      documentId: "d1",
      pages: 2,
      readCount: 0,
      playback: { status: "idle", hasError: false },
    });
    debug.mockRestore();
  });

  it("keeps snapshot identity when nothing changes and slice identity otherwise", () => {
    const s = new DocumentStore();
    s.load("d1", makeManifest());
    const a = s.getSnapshot();
    s.setPlayback({ status: "idle" });
    s.setViewport({ zoom: 1 });
    s.setRead(new Set());
    expect(s.getSnapshot()).toBe(a);
    s.setPlayback({ status: "streaming" });
    const b = s.getSnapshot();
    expect(b).not.toBe(a);
    expect(b.viewport).toBe(a.viewport);
    expect(b.manifest).toBe(a.manifest);
    s.setViewport({ zoom: 2 });
    expect(s.getSnapshot().playback).toBe(b.playback);
  });

  it("compares errors by value, supports null patches and read sets", () => {
    const s = new DocumentStore();
    s.setPlayback({ error: { message: "x", retryable: true } });
    const a = s.getSnapshot();
    s.setPlayback({ error: { message: "x", retryable: true } });
    expect(s.getSnapshot()).toBe(a);
    s.setPlayback({ error: null, activeWordIndex: undefined });
    expect(s.getSnapshot().playback.error).toBeNull();
    s.setRead(new Set(["a"]));
    const r = s.getSnapshot();
    s.setRead(new Set(["a"]));
    expect(s.getSnapshot()).toBe(r);
    s.setRead(new Set(["b"]));
    expect(s.getSnapshot()).not.toBe(r);
  });

  it("notifies subscribers until unsubscribed and loads fresh document defaults", () => {
    const s = new DocumentStore();
    const l = vi.fn();
    const off = s.subscribe(l);
    s.setPlayback({ speed: 1.5, voice: "af" });
    expect(l).toHaveBeenCalledTimes(1);
    s.load("d1", makeManifest());
    expect(s.getSnapshot().playback).toMatchObject({ speed: 1, voice: "", status: "idle" });
    off();
    s.setPlayback({ speed: 2 });
    expect(l).toHaveBeenCalledTimes(2);
  });

  it("setManifest swaps the pages but keeps playback, read marks and viewport", () => {
    const s = new DocumentStore();
    const manifest = makeManifest();
    s.load("d1", manifest);
    s.setPlayback({ status: "paused", activeElementId: "el_002", speed: 1.5 });
    s.setRead(new Set(["el_001"]));
    s.setViewport({ currentPage: 2 });
    const before = s.getSnapshot();
    const more = {
      ...manifest,
      pages: [
        ...manifest.pages,
        { index: 2, width_pt: 1, height_pt: 1, elements: [{ ...manifest.pages[0].elements[0], id: "el_009" }] },
      ],
    };
    s.setManifest(more);
    const after = s.getSnapshot();
    expect(after.manifest).toBe(more);
    expect(after.playback).toBe(before.playback);
    expect(after.readElementIds).toBe(before.readElementIds);
    expect(after.viewport).toBe(before.viewport);
    expect(s.orderedElementIds()).toEqual(["el_001", "el_002", "el_003", "el_009"]);
    expect(() => s.setManifest({ ...more, document_id: "other" })).toThrow();
  });
});
