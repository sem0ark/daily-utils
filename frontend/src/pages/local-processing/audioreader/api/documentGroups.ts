import { isJobActive } from "../../local-server/types";
import type { DocumentJob, PageRange } from "../contracts";

export type GroupStatus = "converting" | "partial" | "ready" | "failed" | "cancelled";

/** A document and the ingest jobs that convert it, a page range each. */
export interface DocumentGroup {
  /** Document id: the id of its first job. */
  id: string;
  title: string;
  fileName: string;
  createdAt: string;
  /** Null until the server has opened the PDF. */
  pageCount: number | null;
  encrypted: boolean;
  /** All jobs except cancelled ones, oldest first. */
  jobs: readonly DocumentJob[];
  completed: readonly DocumentJob[];
  active: readonly DocumentJob[];
  /** Failed jobs whose pages nothing else covers. They hold up auto-continue until retried. */
  failed: readonly DocumentJob[];
  /** Number of pages that are converted. */
  convertedPages: number;
  status: GroupStatus;
}

const rangeOf = (job: DocumentJob): PageRange | null => job.meta.pages ?? null;

const covers = (outer: PageRange, inner: PageRange) => outer[0] <= inner[0] && inner[1] <= outer[1];

/** Union of page ranges, sorted and merged. */
export function mergeRanges(ranges: readonly PageRange[]): PageRange[] {
  const sorted = [...ranges].sort((a, b) => a[0] - b[0]);
  const out: [number, number][] = [];
  for (const [start, end] of sorted) {
    const last = out[out.length - 1];
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else out.push([start, end]);
  }
  return out;
}

export const pagesIn = (ranges: readonly PageRange[]) => mergeRanges(ranges).reduce((n, [a, b]) => n + (b - a), 0);

/** Ranges that auto-continue must not request again: converted, queued or running. */
export const takenRanges = (group: DocumentGroup): PageRange[] =>
  [...group.completed, ...group.active].map(rangeOf).filter((r): r is PageRange => r !== null);

function buildGroup(id: string, all: DocumentJob[]): DocumentGroup {
  const ordered = [...all].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const live = ordered.filter((job) => job.status !== "cancelled");
  const first = ordered[0];
  const completed = live.filter((job) => job.status === "completed");
  const active = live.filter((job) => isJobActive(job.status));
  const held = [...completed, ...active].map(rangeOf).filter((r): r is PageRange => r !== null);
  const failed = live.filter((job) => {
    if (job.status !== "failed") return false;
    const range = rangeOf(job);
    return !range || !held.some((h) => covers(h, range));
  });
  const pageCount = ordered.map((job) => job.meta.page_count).find((n) => n != null) ?? null;
  const convertedPages = pagesIn(completed.map(rangeOf).filter((r): r is PageRange => r !== null));
  let status: GroupStatus;
  if (active.length) status = "converting";
  else if (pageCount !== null && convertedPages >= pageCount) status = "ready";
  else if (convertedPages > 0) status = "partial";
  else if (failed.length) status = "failed";
  else status = live.length ? "partial" : "cancelled";
  return {
    id,
    title: first.meta.title || first.file_name,
    fileName: first.file_name,
    createdAt: first.created_at,
    pageCount,
    encrypted: ordered.some((job) => job.meta.encrypted),
    jobs: live,
    completed,
    active,
    failed,
    convertedPages,
    status,
  };
}

/** Groups ingest jobs by document, newest document first. */
export function groupDocuments(jobs: readonly DocumentJob[]): DocumentGroup[] {
  const byDocument = new Map<string, DocumentJob[]>();
  for (const job of jobs) {
    const id = job.meta.document_id ?? job.job_id;
    byDocument.set(id, [...(byDocument.get(id) ?? []), job]);
  }
  return [...byDocument].map(([id, all]) => buildGroup(id, all)).sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

/** The running job, else the first queued one: what the library shows progress for. */
export const currentJob = (group: DocumentGroup): DocumentJob | undefined =>
  group.active.find((job) => job.status === "processing") ?? group.active[0];
