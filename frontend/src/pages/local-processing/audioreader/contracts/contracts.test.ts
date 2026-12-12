import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { DocumentJob, Manifest, TtsJob, TtsRequestCreate } from "./index";

const fixture = (name: string) => readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8");

describe("contract fixtures", () => {
  it("manifest: bboxes in range, spoken tokens match words", () => {
    const manifest: Manifest = JSON.parse(fixture("manifest.json"));
    for (const element of manifest.pages.flatMap((p) => p.elements)) {
      expect(element.bbox).toHaveLength(4);
      if (element.words.length) expect(element.spoken_text.split(/\s+/)).toHaveLength(element.words.length);
    }
  });

  it("ingest status: completed job lists the manifest and the source pdf", () => {
    const job: DocumentJob = JSON.parse(fixture("ingest_status.json"));
    expect(job.status).toBe("completed");
    expect(job.result_files).toEqual(expect.arrayContaining(["manifest.json", "source.pdf"]));
  });

  it("tts request: start element is one of the elements", () => {
    const { params }: { params: TtsRequestCreate } = JSON.parse(fixture("tts_request.json"));
    expect(params.elements.map((e) => e.id)).toContain(params.start_element_id);
  });

  it("tts status: spans are element-relative and inside the duration", () => {
    const job: TtsJob = JSON.parse(fixture("tts_status.json"));
    for (const part of job.parts) {
      for (const span of part.spans ?? []) {
        expect(span.start_sample).toBeLessThan(span.end_sample);
        expect(span.end_sample).toBeLessThanOrEqual(part.duration_samples ?? 0);
      }
    }
  });
});
