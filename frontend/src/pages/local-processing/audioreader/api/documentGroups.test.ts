import { describe, expect, it } from "vitest";
import { doc } from "../library/fixtures";
import type { JobStatus } from "../../local-server/types";
import type { DocumentJob, PageRange } from "../contracts";
import { currentJob, groupDocuments, mergeRanges, pagesIn, takenRanges } from "./documentGroups";

let clock = 0;
const job = (
  id: string,
  status: JobStatus,
  pages: PageRange,
  patch: Partial<DocumentJob["meta"]> = {},
  documentId = "d1",
) =>
  doc(status, {
    job_id: id,
    created_at: new Date(Date.UTC(2026, 0, 1, 0, 0, clock++)).toISOString(),
    meta: { document_id: documentId, pages, title: "Book", stage: null, page_count: 100, encrypted: false, ...patch },
  });

const only = (jobs: DocumentJob[]) => {
  const groups = groupDocuments(jobs);
  expect(groups).toHaveLength(1);
  return groups[0];
};

describe("mergeRanges / pagesIn", () => {
  it("merges touching and overlapping ranges", () => {
    expect(
      mergeRanges([
        [20, 40],
        [0, 20],
        [30, 50],
        [60, 70],
      ]),
    ).toEqual([
      [0, 50],
      [60, 70],
    ]);
    expect(
      pagesIn([
        [0, 20],
        [10, 30],
      ]),
    ).toBe(30);
  });
});

describe("groupDocuments", () => {
  it("groups jobs by document, newest document first", () => {
    const groups = groupDocuments([
      job("a", "completed", [0, 20], {}, "d1"),
      job("b", "completed", [0, 20], {}, "d2"),
      job("c", "completed", [20, 40], {}, "d1"),
    ]);
    expect(groups.map((g) => g.id)).toEqual(["d2", "d1"]);
    expect(groups[1].jobs.map((j) => j.job_id)).toEqual(["a", "c"]);
  });

  it("is converting while any job is active and counts converted pages", () => {
    const group = only([
      job("a", "completed", [0, 20]),
      job("b", "processing", [20, 40]),
      job("c", "pending", [40, 60]),
    ]);
    expect(group.status).toBe("converting");
    expect(group.convertedPages).toBe(20);
    expect(currentJob(group)?.job_id).toBe("b");
    expect(takenRanges(group)).toEqual([
      [0, 20],
      [20, 40],
      [40, 60],
    ]);
  });

  it("is partial when idle with gaps and ready when every page is covered", () => {
    expect(only([job("a", "completed", [0, 20])]).status).toBe("partial");
    expect(only([job("a", "completed", [0, 50]), job("b", "completed", [50, 100])]).status).toBe("ready");
  });

  it("ignores cancelled jobs, and a document with only those is cancelled", () => {
    const group = only([job("a", "completed", [0, 20]), job("b", "cancelled", [20, 40])]);
    expect(group.jobs.map((j) => j.job_id)).toEqual(["a"]);
    expect(only([job("a", "cancelled", [0, 20])]).status).toBe("cancelled");
  });

  it("reports a failed range until something else covers it", () => {
    const failed = job("b", "failed", [20, 40]);
    const stuck = only([job("a", "completed", [0, 20]), failed]);
    expect(stuck.failed.map((j) => j.job_id)).toEqual(["b"]);
    expect(stuck.status).toBe("partial");
    expect(only([failed]).status).toBe("failed");
    const retried = only([job("a", "completed", [0, 20]), failed, job("c", "processing", [20, 40])]);
    expect(retried.failed).toEqual([]);
  });

  it("takes page count, title and encryption from the jobs", () => {
    const group = only([
      job("a", "failed", [0, 20], { page_count: null, encrypted: true }),
      job("b", "pending", [20, 40], { page_count: 90 }),
    ]);
    expect(group).toMatchObject({ pageCount: 90, title: "Book", encrypted: true });
  });
});
