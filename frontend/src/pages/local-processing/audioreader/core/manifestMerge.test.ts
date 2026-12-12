import { describe, expect, it } from "vitest";
import type { ManifestPart, Page } from "../contracts";
import { mergeParts } from "./manifestMerge";

const page = (index: number, text = `t${index}`): Page => ({
  index,
  width_pt: 100 + index,
  height_pt: 200,
  elements: [{ id: `p${index + 1}_e1`, type: "text", bbox: [0, 0, 1, 1], text, spoken_text: text, words: [] }],
});
const sizes: [number, number][] = [0, 1, 2, 3, 4].map((i) => [100 + i, 200]);
const part = (first: number, end: number, extra: Partial<ManifestPart> = {}): ManifestPart => ({
  schema_version: 1,
  document_id: "d",
  title: "T",
  page_count: 5,
  first_page: first,
  end_page: end,
  page_sizes: sizes,
  pages: Array.from({ length: end - first }, (_, i) => page(first + i)),
  ...extra,
});

describe("mergeParts", () => {
  it("is null without parts", () => expect(mergeParts([])).toBeNull());

  it("keeps every page of the document, pending ones sized and empty", () => {
    const merged = mergeParts([part(0, 2)])!;
    expect(merged.pages.map((p) => p.index)).toEqual([0, 1, 2, 3, 4]);
    expect(merged.pages.map((p) => !!p.pending)).toEqual([false, false, true, true, true]);
    expect(merged.pages[3]).toMatchObject({ width_pt: 103, height_pt: 200, elements: [] });
    expect(merged.page_count).toBe(5);
  });

  it("is independent of the order parts arrive in", () => {
    const a = mergeParts([part(0, 2), part(2, 5)]);
    const b = mergeParts([part(2, 5), part(0, 2)]);
    expect(b?.pages).toEqual(a?.pages);
    expect(a?.pages.every((p) => !p.pending)).toBe(true);
  });

  it("lets a later part replace an overlapping page", () => {
    const merged = mergeParts([part(0, 3), part(2, 5, { pages: [page(2, "new"), page(3), page(4)] })])!;
    expect(merged.pages[2].elements[0].text).toBe("new");
  });
});
