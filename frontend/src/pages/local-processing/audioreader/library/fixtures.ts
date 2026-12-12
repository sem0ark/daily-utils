import type { JobStatus } from "../../local-server/types";
import { groupDocuments, type DocumentGroup } from "../api/documentGroups";
import type { DocumentJob } from "../contracts";

/** Test/dev fixture factory for an ingest job. */
export const doc = (status: JobStatus, patch: Partial<DocumentJob> = {}): DocumentJob => ({
  job_id: `doc_${status}`,
  processor: "audioreader",
  file_name: `sample_${status}.pdf`,
  created_at: "2026-01-01T00:00:00Z",
  status,
  progress: status === "processing" ? 42 : status === "completed" ? 100 : 10,
  pages_completed: 0,
  total_pages: 0,
  message: "",
  error: status === "failed" ? "worker exited with code 1" : null,
  result_files: status === "completed" ? ["manifest.json", "source.pdf"] : [],
  meta: {
    document_id: `doc_${status}`,
    pages: [0, 12],
    title: `Sample ${status}`,
    stage: status === "processing" ? "ocr" : null,
    page_count: status === "completed" ? 12 : null,
    encrypted: false,
  },
  parts: [],
  ...patch,
});

/** A document group built from jobs, the way the library derives it. */
export const group = (...jobs: DocumentJob[]): DocumentGroup => groupDocuments(jobs)[0];

/** `doc()` with the document fields spelled out. */
export const job = (
  status: JobStatus,
  jobId: string,
  pages: [number, number],
  meta: Partial<DocumentJob["meta"]> = {},
) =>
  doc(status, {
    job_id: jobId,
    created_at: `2026-01-01T00:00:${String(jobId.charCodeAt(0) % 60).padStart(2, "0")}Z`,
    meta: {
      document_id: "d",
      pages,
      title: "Book",
      stage: status === "processing" ? "ocr" : null,
      page_count: 100,
      encrypted: false,
      ...meta,
    },
  });
