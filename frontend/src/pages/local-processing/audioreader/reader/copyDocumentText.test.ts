import { describe, expect, it } from "vitest";
import { documentText } from "./copyDocumentText";
import type { Manifest } from "../contracts";

const manifest = (overrides: Partial<Manifest> = {}): Manifest => ({
  schema_version: 1,
  document_id: "doc",
  title: "Document",
  page_count: 2,
  pages: [
    {
      index: 0,
      width_pt: 612,
      height_pt: 792,
      elements: [
        { id: "text", type: "text", bbox: [0, 0, 1, 1], text: "Original 42", spoken_text: "Original forty two", words: [] },
        { id: "formula", type: "formula", bbox: [0, 0, 1, 1], text: "x^2 + y^2", spoken_text: "x squared plus y squared", words: [] },
      ],
    },
    { index: 1, width_pt: 612, height_pt: 792, elements: [], pending: true },
  ],
  ...overrides,
});

describe("documentText", () => {
  it("copies original values, not pronounced values, in reading order", () => {
    expect(documentText(manifest())).toBe("Original 42\n\nx^2 + y^2");
  });

  it("excludes pending pages and blank elements", () => {
    expect(
      documentText(
        manifest({
          pages: [
            {
              index: 0,
              width_pt: 1,
              height_pt: 1,
              elements: [
                {
                  id: "blank",
                  type: "text",
                  bbox: [0, 0, 1, 1],
                  text: "  ",
                  spoken_text: "ignored",
                  words: [],
                },
              ],
            },
            {
              index: 1,
              width_pt: 1,
              height_pt: 1,
              elements: [
                {
                  id: "pending",
                  type: "text",
                  bbox: [0, 0, 1, 1],
                  text: "not copied",
                  spoken_text: "not copied",
                  words: [],
                },
              ],
              pending: true,
            },
          ],
        }),
      ),
    ).toBe("");
  });
});
