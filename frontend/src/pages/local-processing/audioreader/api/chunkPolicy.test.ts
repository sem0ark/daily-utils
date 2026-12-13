import { describe, expect, it } from "vitest";
import { CHUNK_PAGES, chunkRange, nextChunk, type ChunkRequest } from "./chunkPolicy";

const ask = (patch: Partial<ChunkRequest> = {}) => nextChunk({ pageCount: 100, taken: [], focusPage: 0, ...patch });

describe("nextChunk", () => {
  it("starts with the first 10 pages", () => expect(ask()).toEqual([0, 10]));

  it("continues after what is taken", () => expect(ask({ taken: [[0, 10]] })).toEqual([10, 20]));

  it("goes to the chunk under the reader first", () => {
    expect(ask({ taken: [[0, 10]], focusPage: 65 })).toEqual([60, 70]);
  });

  it("goes on after the reader's chunk, then wraps to the earliest gap", () => {
    expect(
      ask({
        taken: [
          [0, 10],
          [60, 70],
        ],
        focusPage: 65,
      }),
    ).toEqual([70, 80]);
    expect(
      ask({
        taken: [
          [0, 10],
          [60, 70],
          [70, 80],
        ],
        focusPage: 65,
      }),
    ).toEqual([80, 90]);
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
    // 15 pages: the server turns [0,10) into [0,15), so the 5-page tail is not requested.
    expect(ask({ pageCount: 15, taken: [[0, 15]] })).toBeNull();
    expect(ask({ pageCount: 15 })).toEqual([0, 10]);
  });

  it("cuts the last chunk at the document end and clamps a focus beyond it", () => {
    expect(chunkRange(8, 90)).toEqual([80, 90]);
    expect(ask({ pageCount: 30, focusPage: 500, taken: [[10, 30]] })).toEqual([0, 10]);
  });

  it("is null for an unknown page count", () => expect(ask({ pageCount: 0 })).toBeNull());

  it("uses 10-page chunks", () => expect(CHUNK_PAGES).toBe(10));
});
