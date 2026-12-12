import type { Manifest } from "../contracts";

/** Copy of contracts/fixtures/manifest.json (kept inline: Vite cannot serve files outside frontend/). */
export const mockManifest: Manifest = {
  schema_version: 1,
  document_id: "doc_01",
  title: "Sample physics notes",
  page_count: 1,
  pages: [
    {
      index: 0,
      width_pt: 612,
      height_pt: 792,
      elements: [
        {
          id: "el_001",
          type: "header",
          bbox: [100, 60, 600, 100],
          text: "Wave functions",
          spoken_text: "Wave functions",
          words: [
            { text: "Wave", bbox: [100, 60, 300, 100] },
            { text: "functions", bbox: [310, 60, 600, 100] },
          ],
        },
        {
          id: "el_014",
          type: "text",
          bbox: [100, 130, 900, 170],
          text: "Consider the wave function:",
          spoken_text: "Consider the wave function:",
          words: [
            { text: "Consider", bbox: [100, 130, 260, 170] },
            { text: "the", bbox: [270, 130, 330, 170] },
            { text: "wave", bbox: [340, 130, 450, 170] },
            { text: "function:", bbox: [460, 130, 640, 170] },
          ],
        },
        {
          id: "el_015",
          type: "formula",
          bbox: [250, 190, 750, 260],
          text: "\\psi(x) = A e^{ikx}",
          spoken_text: "psi of x equals A times e to the power of i k x",
          words: [],
        },
      ],
    },
  ],
};
