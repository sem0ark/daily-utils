import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AudioSessionRunner } from "./AudioSessionRunner";
import { DocumentStore } from "./DocumentStore";
import { FakeClip, FakeTtsClient, httpError, makeManifest, SAMPLES_PER_WORD } from "./testkit";

function setup(options: { autoReady?: boolean; blockPlayback?: boolean } = {}) {
  const store = new DocumentStore();
  store.load("d1", makeManifest());
  const client = new FakeTtsClient({ el_001: 3, el_002: 1, el_003: 2 });
  client.autoReady = options.autoReady ?? false;
  const clips = new Map<string, FakeClip>();
  let nextClipName = 0;
  const created: FakeClip[] = [];
  let frames: (() => void)[] = [];
  let nextFrameId = 1;
  const runner = new AudioSessionRunner({
    store,
    client,
    createClip: () => {
      const clip = new FakeClip();
      if (options.blockPlayback) clip.playError = new Error("NotAllowedError");
      created.push(clip);
      clips.set(`clip${nextClipName++}`, clip);
      return clip;
    },
    raf: (callback) => {
      frames.push(callback);
      return nextFrameId++;
    },
    caf: () => undefined,
  });
  const frame = () => {
    const run = frames;
    frames = [];
    run.forEach((callback) => callback());
  };
  const playback = () => store.getSnapshot().playback;
  /** Lets promise continuations and zero-delay timers run. */
  const settle = async () => {
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);
  };
  const clipFor = (index: number) => created[index];
  return { store, client, runner, playback, frame, settle, created, clipFor };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("AudioSessionRunner", () => {
  it("creates one request with the whole document and plays when the first file is ready", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    expect(t.playback()).toMatchObject({ status: "connecting", activeElementId: "el_001" });
    await t.settle();
    expect(t.client.created).toHaveLength(1);
    expect(t.client.created[0]).toMatchObject({
      document_id: "d1",
      start_element_id: "el_001",
      voice: "default",
      speed: 1,
    });
    expect(t.client.created[0].elements.map((e) => e.id)).toEqual(["el_001", "el_002", "el_003"]);
    expect(t.playback().status).toBe("streaming");
    expect(t.created[0].playing).toBe(true);
  });

  it("polls with the short interval until the paragraph is ready, then plays", async () => {
    const t = setup();
    t.runner.play();
    await t.settle();
    expect(t.playback().status).toBe("connecting");
    await vi.advanceTimersByTimeAsync(130);
    expect(t.client.statusCalls).toBe(1);
    t.client.ready.add("el_001");
    await vi.advanceTimersByTimeAsync(130);
    expect(t.playback().status).toBe("streaming");
  });

  it("stops polling once the window is ready", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    await vi.advanceTimersByTimeAsync(5000);
    expect(t.client.statusCalls).toBe(0);
  });

  it("backs off on poll errors and fails with a retryable error after repeated failures", async () => {
    const t = setup();
    t.runner.play();
    await t.settle();
    t.client.statusError = httpError(0, "offline");
    await vi.advanceTimersByTimeAsync(20_000);
    expect(t.playback()).toMatchObject({ status: "error", error: { message: "connection lost", retryable: true } });
    expect(t.client.statusCalls).toBe(5);
  });

  it("highlights words from per-paragraph spans against the clip clock", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    t.frame();
    expect(t.playback().activeWordIndex).toBe(0);
    t.clipFor(0).currentTime = (SAMPLES_PER_WORD * 1.5) / 24000;
    t.frame();
    expect(t.playback().activeWordIndex).toBe(1);
  });

  it("hands over to the next prefetched paragraph when a clip ends", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    expect(t.created).toHaveLength(3);
    t.clipFor(0).finish();
    expect(t.playback()).toMatchObject({ status: "streaming", activeElementId: "el_002" });
    expect(t.clipFor(1).playing).toBe(true);
    expect(t.store.getSnapshot().readElementIds).toEqual(new Set(["el_001"]));
  });

  it("waits in connecting when the next paragraph is not downloaded yet, then continues", async () => {
    const t = setup();
    t.client.ready.add("el_001");
    t.runner.play();
    await t.settle();
    t.clipFor(0).finish();
    expect(t.playback()).toMatchObject({ status: "connecting", activeElementId: "el_002" });
    t.client.ready.add("el_002");
    await vi.advanceTimersByTimeAsync(500);
    expect(t.playback()).toMatchObject({ status: "streaming", activeElementId: "el_002" });
  });

  it("ends after the last paragraph and cancels the request", async () => {
    const t = setup({ autoReady: true });
    t.runner.play("el_003");
    await t.settle();
    t.clipFor(0).finish();
    expect(t.playback().status).toBe("ended");
    expect(t.store.getSnapshot().readElementIds.size).toBe(3);
    expect(t.client.cancelled).toEqual(["req_1"]);
  });

  it("waits at the last converted paragraph and continues when later pages are converted", async () => {
    const t = setup({ autoReady: true });
    const full = t.store.getSnapshot().manifest!;
    // Page 2 is not converted yet: pages after the last element are pending placeholders.
    t.store.setManifest({
      ...full,
      pages: [full.pages[0], { ...full.pages[1], elements: [], pending: true }],
    });
    t.runner.play("el_002");
    await t.settle();
    t.clipFor(0).finish();
    expect(t.playback()).toMatchObject({ status: "waiting", activeElementId: "el_002" });
    expect(t.store.getSnapshot().readElementIds.size).toBe(1); // not "finished": el_002 is still current

    t.store.setManifest(full); // the next job delivered page 2
    await t.settle();
    expect(t.playback()).toMatchObject({ status: "streaming", activeElementId: "el_003" });
    expect(t.client.created).toHaveLength(2); // the first request did not know el_003
    expect(t.client.created[1].start_element_id).toBe("el_003");
  });

  it("jumping back to a heard paragraph reuses its clip: no new request, no download, instant play", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    t.clipFor(0).finish();
    t.clipFor(1).finish();
    const fetchedBefore = t.client.fetched.length;
    t.runner.seekToElement("el_001");
    expect(t.playback()).toMatchObject({ status: "streaming", activeElementId: "el_001" });
    expect(t.client.created).toHaveLength(1);
    expect(t.client.fetched).toHaveLength(fetchedBefore);
    expect(t.clipFor(0).plays).toBe(2);
    await t.settle();
    expect(t.client.prioritized[t.client.prioritized.length - 1]).toMatchObject({ focus_element_id: "el_001" });
  });

  it("seeking forward to an unrendered paragraph prioritizes it and plays when ready", async () => {
    const t = setup();
    t.client.ready.add("el_001");
    t.runner.play();
    await t.settle();
    t.runner.seekToElement("el_003");
    expect(t.playback()).toMatchObject({ status: "connecting", activeElementId: "el_003" });
    await t.settle();
    expect(t.client.prioritized[0]).toMatchObject({ focus_element_id: "el_003" });
    t.client.ready.add("el_003");
    await vi.advanceTimersByTimeAsync(500);
    expect(t.playback()).toMatchObject({ status: "streaming", activeElementId: "el_003" });
    expect(t.clipFor(0).playing).toBe(false);
  });

  it("pauses and resumes the active clip", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    t.runner.pause();
    expect(t.playback().status).toBe("paused");
    expect(t.clipFor(0).playing).toBe(false);
    t.runner.resume();
    expect(t.playback().status).toBe("streaming");
    expect(t.clipFor(0).playing).toBe(true);
  });

  it("seeking while paused starts playing the target", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    t.runner.pause();
    t.runner.seekToElement("el_002");
    expect(t.playback()).toMatchObject({ status: "streaming", activeElementId: "el_002" });
  });

  it("a speed change replaces the request from the active paragraph and drops old clips", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    t.runner.setSpeed(1.5);
    await t.settle();
    expect(t.client.created.map((c) => c.speed)).toEqual([1, 1.5]);
    expect(t.client.created[1].start_element_id).toBe("el_001");
    expect(t.client.cancelled).toEqual(["req_1"]);
    expect(t.clipFor(0).disposed).toBe(true);
    expect(t.playback()).toMatchObject({ status: "streaming", speed: 1.5 });
  });

  it("a voice change restarts like a speed change", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    t.runner.setVoice("af_heart");
    await t.settle();
    expect(t.client.created.map((c) => c.voice)).toEqual(["default", "af_heart"]);
  });

  it("changing speed while idle only stores the preference", async () => {
    const t = setup();
    t.runner.setSpeed(2);
    await t.settle();
    expect(t.client.created).toHaveLength(0);
    expect(t.playback().speed).toBe(2);
  });

  it("derives the lookahead from measured synthesis statistics", async () => {
    const t = setup({ autoReady: true });
    t.client.avgRender = 8;
    t.client.avgAudio = 2;
    t.runner.play();
    await t.settle();
    t.runner.setSpeed(1.25);
    await t.settle();
    expect(t.client.created[1].lookahead).toBe(6);
  });

  it("reports a server error on create as a retryable error and Retry creates a new request", async () => {
    const t = setup({ autoReady: true });
    t.client.createError = httpError(503, "TTS unavailable");
    t.runner.play();
    await t.settle();
    expect(t.playback()).toMatchObject({
      status: "error",
      error: { message: "Speech service unavailable", retryable: true },
    });
    t.client.createError = null;
    t.runner.play();
    await t.settle();
    expect(t.playback()).toMatchObject({ status: "streaming", error: null });
  });

  it("fails when the active paragraph failed to render", async () => {
    const t = setup();
    t.client.failed.set("el_001", "model crashed");
    t.runner.play();
    await t.settle();
    expect(t.playback()).toMatchObject({ status: "error", error: { message: "model crashed", retryable: true } });
  });

  it("reports blocked autoplay", async () => {
    const t = setup({ autoReady: true, blockPlayback: true });
    t.runner.play();
    await t.settle();
    expect(t.playback().error?.message).toMatch(/blocked/);
  });

  it("ignores a play() that was interrupted by a seek", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    const abort = new Error("interrupted");
    abort.name = "AbortError";
    t.clipFor(0).playError = abort;
    t.runner.seekToElement("el_001");
    t.runner.seekToElement("el_003");
    await t.settle();
    expect(t.playback()).toMatchObject({ status: "streaming", activeElementId: "el_003", error: null });
  });

  it("reopens the request when the server forgot it", async () => {
    const t = setup();
    t.runner.play();
    await t.settle();
    t.client.statusError = httpError(404, "Unknown TTS request");
    await vi.advanceTimersByTimeAsync(150);
    t.client.statusError = null;
    await t.settle();
    expect(t.client.created).toHaveLength(2);
  });

  it("stop cancels the request and goes idle", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    t.runner.stop();
    expect(t.playback().status).toBe("idle");
    expect(t.client.cancelled).toEqual(["req_1"]);
    expect(t.clipFor(0).disposed).toBe(true);
  });

  it("ignores a request that finished creating after stop", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    t.runner.stop();
    await t.settle();
    expect(t.playback().status).toBe("idle");
    expect(t.client.cancelled).toEqual(["req_1"]);
  });

  it("dispose releases everything and ignores later calls", async () => {
    const t = setup({ autoReady: true });
    t.runner.play();
    await t.settle();
    t.runner.dispose();
    t.runner.play();
    expect(t.client.created).toHaveLength(1);
    expect(t.clipFor(0).disposed).toBe(true);
  });

  it("does nothing without a manifest or for unknown elements", async () => {
    const t = setup();
    t.runner.seekToElement("nope");
    t.runner.play("nope");
    await t.settle();
    expect(t.client.created).toHaveLength(0);
  });
});
