import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { LocalServerError, localApi } from "../../local-server/api";
import { isJobActive } from "../../local-server/types";
import { AUDIOREADER_PROCESSOR, type DocumentJob, type PageRange } from "../contracts";
import { CHUNK_PAGES, chunkIndexOf, nextChunk } from "./chunkPolicy";
import { groupDocuments, takenRanges, type DocumentGroup } from "./documentGroups";
import { forgetPassword, isPaused, passwordFor, rememberPassword, setPaused } from "./sessionState";

export const POLL_INTERVAL_MS = 1000;
/** Jobs per document that may wait on the server: one running and one queued behind it. */
export const MAX_ACTIVE_PER_DOCUMENT = 2;

export const hasActive = (jobs: readonly DocumentJob[]) => jobs.some((job) => isJobActive(job.status));

/** Replace-or-prepend (newest first) a job in a list. */
export function upsert(jobs: readonly DocumentJob[], job: DocumentJob): DocumentJob[] {
  return jobs.some((j) => j.job_id === job.job_id)
    ? jobs.map((j) => (j.job_id === job.job_id ? job : j))
    : [job, ...jobs];
}

const toError = (e: unknown) => (e instanceof LocalServerError ? e : new LocalServerError(0, String(e)));
const pagesParam = ([start, end]: PageRange) => `${start}-${end}`;

export interface DocumentsOptions {
  /** The document being read and the page the reader is on (0-based): it is converted first. */
  focus?: { documentId: string; page: number };
  /** Password for the focused document, when it is encrypted (also remembered for this tab). */
  password?: string;
  /** @deprecated Continuation is always manual. */
  autoContinue?: boolean;
}

export interface UseDocuments {
  documents: DocumentGroup[];
  /** True until the first list response (or failure) arrives. */
  loading: boolean;
  /** Last list/poll/continue error; cleared on the next success. */
  error: LocalServerError | null;
  /** Uploads a PDF and starts converting its first pages. The document id is the job id. */
  upload: (file: File, password?: string) => Promise<DocumentJob>;
  /** Stops converting: cancels running and queued jobs; converted pages are kept. */
  stop: (documentId: string) => Promise<void>;
  /** Lets auto-continue work on a stopped document again. */
  resume: (documentId: string) => void;
  /** Re-requests the pages of failed jobs. */
  retry: (group: DocumentGroup) => Promise<void>;
  /** Removes the document with all its jobs and files. */
  remove: (documentId: string) => Promise<void>;
  refresh: () => Promise<void>;
}

/**
 * Lists documents (groups of ingest jobs) and keeps converting them: whenever a document has
 * room for another job, the next 20 pages are requested, those under the reader first. Polls once
 * a second only while a job is pending or processing. `enabled=false` pauses all requests.
 */
export function useDocuments(enabled = true, options: DocumentsOptions = {}): UseDocuments {
  const [jobs, setJobs] = useState<DocumentJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<LocalServerError | null>(null);
  const alive = useRef(true);
  const busy = useRef(new Set<string>());
  /** Documents whose last continue request was refused; cleared when the user acts. */
  const blocked = useRef(new Set<string>());
  const { focus, password } = options;
  // Deliberately starts disabled: a hook remount must never resume conversion after reload.
  const [continueEnabled, setContinueEnabled] = useState(false);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    try {
      const list = await localApi.listJobs<DocumentJob>(AUDIOREADER_PROCESSOR);
      if (!alive.current) return;
      setJobs(list);
      setError(null);
    } catch (e) {
      if (alive.current) setError(toError(e));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (enabled) void refresh();
  }, [enabled, refresh]);

  const polling = enabled && hasActive(jobs);
  useEffect(() => {
    if (!polling) return;
    const timer = setInterval(() => void refresh(), POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [polling, refresh]);

  const documents = useMemo(() => groupDocuments(jobs), [jobs]);

  const submit = useCallback(async (documentId: string, range: PageRange, pw?: string) => {
    const job = await localApi.createJob<DocumentJob>(AUDIOREADER_PROCESSOR, {
      document_id: documentId,
      pages: range,
      ...(pw ? { password: pw } : {}),
    });
    if (alive.current) setJobs((current) => upsert(current, job));
    return job;
  }, []);

  /** Removes jobs that were cancelled so they do not pile up; the document stays while others remain. */
  const dropJobs = useCallback(async (ids: readonly string[]) => {
    for (const id of ids) await localApi.deleteJob(id).catch(() => undefined);
  }, []);

  // Auto-continue: top up each document that has room, one request at a time.
  useEffect(() => {
    if (!enabled || !continueEnabled) return;
    if (focus && password) rememberPassword(focus.documentId, password);
    for (const group of documents) {
      if (busy.current.has(group.id) || blocked.current.has(group.id) || isPaused(group.id)) continue;
      if (group.pageCount === null || group.failed.length || group.status === "ready") continue;
      if (group.status === "cancelled") continue;
      const pw = passwordFor(group.id);
      if (group.encrypted && !pw) continue;
      const focusPage = focus?.documentId === group.id ? focus.page : 0;
      const range = nextChunk({ pageCount: group.pageCount, taken: takenRanges(group), focusPage });
      if (!range) continue;
      const urgent = focus?.documentId === group.id && chunkIndexOf(focusPage) === chunkIndexOf(range[0]);
      const queued = group.active.filter((job) => job.status === "pending").map((job) => job.job_id);
      if (group.active.length >= MAX_ACTIVE_PER_DOCUMENT && !(urgent && queued.length)) continue;
      busy.current.add(group.id);
      void (async () => {
        try {
          // The reader moved: what waits in the queue gives way to the pages being read.
          if (urgent && queued.length) {
            await dropJobs(queued); // cancels ...
            await dropJobs(queued); // ... and removes
          }
          await submit(group.id, range, pw);
          // A user action authorizes one continuation only. Never chain more work.
          setContinueEnabled(false);
        } catch (e) {
          blocked.current.add(group.id);
          if (e instanceof LocalServerError && e.status === 400) forgetPassword(group.id);
          if (alive.current) setError(toError(e));
        } finally {
          busy.current.delete(group.id);
          if (alive.current) void refresh();
        }
      })();
    }
  }, [documents, enabled, continueEnabled, focus, password, submit, dropJobs, refresh]);

  const upload = useCallback(async (file: File, pw?: string) => {
    const job = await localApi.submitJob<DocumentJob>(file, AUDIOREADER_PROCESSOR, pw, undefined, {
      pages: pagesParam([0, CHUNK_PAGES]),
    }); // errors propagate; caller keeps the file
    if (pw) rememberPassword(job.job_id, pw);
    setPaused(job.job_id, false);
    if (alive.current) setJobs((current) => upsert(current, job));
    return job;
  }, []);

  const jobsOf = useCallback(
    async (documentId: string) =>
      (await localApi.listJobs<DocumentJob>(AUDIOREADER_PROCESSOR)).filter(
        (job) => (job.meta.document_id ?? job.job_id) === documentId,
      ),
    [],
  );

  const stop = useCallback(
    async (documentId: string) => {
      setPaused(documentId, true);
      const mine = await jobsOf(documentId);
      const active = mine.filter((job) => isJobActive(job.status)).map((job) => job.job_id);
      for (const id of active) await localApi.deleteJob(id); // cancels
      if (mine.length > active.length) await dropJobs(active); // removes the cancelled records
      await refresh();
    },
    [jobsOf, dropJobs, refresh],
  );

  const resume = useCallback(
    (documentId: string) => {
      setContinueEnabled(true);
      setPaused(documentId, false);
      blocked.current.delete(documentId);
      void refresh();
    },
    [refresh],
  );

  const retry = useCallback(
    async (group: DocumentGroup) => {
      setContinueEnabled(true);
      setPaused(group.id, false);
      blocked.current.delete(group.id);
      const range = group.failed[0]?.meta.pages;
      if (range) await submit(group.id, range, passwordFor(group.id));
      await refresh();
    },
    [submit, refresh],
  );

  /** Cancels what runs, then deletes every record: the last one takes the files with it. */
  const remove = useCallback(
    async (documentId: string) => {
      for (let pass = 0; pass < 3; pass++) {
        const mine = await jobsOf(documentId);
        if (!mine.length) break;
        for (const job of mine) await localApi.deleteJob(job.job_id);
      }
      forgetPassword(documentId);
      setPaused(documentId, false);
      await refresh();
    },
    [jobsOf, refresh],
  );

  return { documents, loading, error, upload, stop, resume, retry, remove, refresh };
}
