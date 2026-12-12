import { describe, expect, it } from "vitest";
import { CHUNK_PAGES, chunkRange, nextChunk, type ChunkRequest } from "./chunkPolicy";

const ask = (patch: Partial<ChunkRequest> = {}) => nextChunk({ pageCount: 100, taken: [], focusPage: 0, ...patch });

describe("nextChunk", () => {
  it("starts with the first 20 pages", () => expect(ask()).toEqual([0, 20]));

  it("continues after what is taken", () => expect(ask({ taken: [[0, 20]] })).toEqual([20, 40]));

  it("goes to the chunk under the reader first", () => {
    expect(ask({ taken: [[0, 20]], focusPage: 65 })).toEqual([60, 80]);
  });

  it("goes on after the reader's chunk, then wraps to the earliest gap", () => {
    expect(
      ask({
        taken: [
          [0, 20],
          [60, 80],
        ],
        focusPage: 65,
      }),
    ).toEqual([80, 100]);
    expect(
      ask({
        taken: [
          [0, 20],
          [60, 80],
          [80, 100],
        ],
        focusPage: 65,
      }),
    ).toEqual([20, 40]);
  });

  it("is null once every page is taken", () => {
    expect(ask({ taken: [[0, 100]] })).toBeNull();
    expect(
      ask({
        taken: [
          [0, 40],
          [40, 100],
        ],
        focusPage: 99,
      }),
    ).toBeNull();
  });

  it("does not split a range that was widened by the server", () => {
    // 25 pages: the server turned [0,20) into [0,25), so the 5-page tail is not requested.
    expect(ask({ pageCount: 25, taken: [[0, 25]] })).toBeNull();
    expect(ask({ pageCount: 25 })).toEqual([0, 20]);
  });

  it("cuts the last chunk at the document end and clamps a focus beyond it", () => {
    expect(chunkRange(4, 90)).toEqual([80, 90]);
    expect(ask({ pageCount: 30, focusPage: 500, taken: [[20, 30]] })).toEqual([0, 20]);
  });

  it("is null for an unknown page count", () => expect(ask({ pageCount: 0 })).toBeNull());

  it("uses 20-page chunks", () => expect(CHUNK_PAGES).toBe(20));
});
