import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import type { TtsJob } from "../contracts";
import { SyncTimeline } from "./SyncTimeline";

const sp = (element_id: string, word_index: number | null, start_sample: number, end_sample: number) => ({
  element_id,
  word_index,
  start_sample,
  end_sample,
});

describe("SyncTimeline", () => {
  it("returns null before first span and handles boundaries, gaps and null word_index", () => {
    const t = new SyncTimeline();
    t.append({ spans: [sp("a", 0, 100, 200), sp("a", 1, 200, 300), sp("b", null, 500, 900)] });
    expect(t.resolve(0)).toBeNull();
    expect(t.resolve(99)).toBeNull();
    expect(t.resolve(100)).toEqual({ elementId: "a", wordIndex: 0 });
    expect(t.resolve(199)).toEqual({ elementId: "a", wordIndex: 0 });
    expect(t.resolve(200)).toEqual({ elementId: "a", wordIndex: 1 });
    expect(t.resolve(400)).toEqual({ elementId: "a", wordIndex: 1 }); // gap keeps previous
    expect(t.resolve(500)).toEqual({ elementId: "b", wordIndex: null });
    expect(t.resolve(10_000)).toEqual({ elementId: "b", wordIndex: null });
  });

  it("resolves words of a ready paragraph from the golden status fixture", () => {
    const status = JSON.parse(
      readFileSync(resolve(__dirname, "../contracts/fixtures/tts_status.json"), "utf8"),
    ) as TtsJob;
    const timeline = new SyncTimeline();
    timeline.append({ spans: status.parts[0].spans ?? [] });
    expect(timeline.resolve(0)).toEqual({ elementId: "p0001_e001", wordIndex: 0 });
    expect(timeline.resolve(30000)).toEqual({ elementId: "p0001_e001", wordIndex: 1 });
  });
});
