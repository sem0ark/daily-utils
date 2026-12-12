import { describe, expect, it } from "vitest";
import { backoffDelay, computeLookahead, pollDelay, LOOKAHEAD_MIN, POLL_BACKOFF_MAX_MS } from "./scheduling";

describe("scheduling", () => {
  it("uses the default lookahead until statistics exist", () => {
    expect(computeLookahead(null, null)).toBe(4);
    expect(computeLookahead(1, null)).toBe(4);
  });

  it("grows the lookahead when synthesis is slower than playback", () => {
    expect(computeLookahead(6, 2)).toBe(5);
    expect(computeLookahead(20, 2)).toBe(12);
  });

  it("clamps the lookahead", () => {
    expect(computeLookahead(0.1, 10)).toBe(LOOKAHEAD_MIN);
    expect(computeLookahead(1000, 1)).toBe(32);
  });

  it("polls faster while waiting for the current paragraph", () => {
    expect(pollDelay(true)).toBeLessThan(pollDelay(false));
  });

  it("backs off exponentially and caps", () => {
    expect([1, 2, 3].map(backoffDelay)).toEqual([250, 500, 1000]);
    expect(backoffDelay(50)).toBe(POLL_BACKOFF_MAX_MS);
  });
});
