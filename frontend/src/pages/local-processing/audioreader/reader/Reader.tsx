import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "wouter";
import { ExclamationTriangleIcon } from "@heroicons/react/24/outline";
import { Button } from "../../../../common/components/buttons";
import { AUDIOREADER_TTS_PROCESSOR, type ManifestPart } from "../contracts";
import { useDocuments } from "../api/useDocuments";
import { currentJob, type DocumentGroup } from "../api/documentGroups";
import { forgetPassword, passwordFor, rememberPassword } from "../api/sessionState";
import { mergeParts } from "../core/manifestMerge";
import { useLocalServerDiscovery } from "../../local-server/localServerContext";
import { AUDIOREADER_PATH } from "../paths";
import { readerApi, type ReaderApi } from "./api";
import { mockManifest } from "./mockManifest";
import { PdfStage, type PdfDocLike } from "../stage/PdfStage";
import { FocusCurrent, PlayerControls, ZoomControls } from "../player/PlayerControls";
import { useStoreSelector } from "../useStoreSelector";
import { createRuntime, loadPdf, type Runtime } from "./runtime";
import { documentText } from "./copyDocumentText";

export interface ReaderProps {
  documentId?: string;
  api?: ReaderApi;
  createRuntimeFn?: typeof createRuntime;
  loadPdfFn?: typeof loadPdf;
  mock?: boolean;
}

const isMock = () => import.meta.env.DEV && new URLSearchParams(location.search).get("mock") === "1";

const panel = "mx-auto flex flex-col gap-2 rounded-lg border-2 p-4";

function PlaybackErrorNotice({ runtime }: { runtime: Runtime }) {
  const error = useStoreSelector(runtime.store, (s) => s.playback.error);
  if (!error) return null;
  return (
    <span
      className="ml-auto flex items-center gap-2 rounded-md border-2 border-amber-500 bg-amber-50 px-2 py-0.5"
      role="alert"
    >
      <ExclamationTriangleIcon className="size-4" aria-hidden /> {error.message}
      <button type="button" className="font-bold text-blue-500 underline" onClick={() => runtime.runner.play()}>
        Retry
      </button>
    </span>
  );
}

function PasswordPrompt({ wrong, onSubmit }: { wrong: boolean; onSubmit: (password: string) => void }) {
  const [value, setValue] = useState("");
  return (
    <form
      className={`${panel} border-neutral-500 bg-neutral-100`}
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit(value);
      }}
    >
      <label htmlFor="pdf-password" className="font-bold">
        This PDF is password protected
      </label>
      <input
        id="pdf-password"
        type="password"
        autoComplete="off"
        autoFocus
        value={value}
        onChange={(event) => setValue(event.target.value)}
        className="h-10 rounded-lg border-2 border-neutral-200 bg-white p-2"
      />
      {wrong && (
        <p role="alert" className="text-sm text-red-700">
          Wrong password. Try again.
        </p>
      )}
      <div className="flex items-center gap-4">
        <button type="submit" className="font-bold text-blue-500 underline" disabled={!value}>
          Open
        </button>
        <Link href={AUDIOREADER_PATH} className="font-bold text-blue-500 underline">
          Back to library
        </Link>
      </div>
    </form>
  );
}

/** How far conversion has come, with the controls to stop it or pick it up again. */
function ConversionStatus({
  group,
  onStop,
  onResume,
  onRetry,
}: {
  group: DocumentGroup;
  onStop: () => void;
  onResume: () => void;
  onRetry: () => void;
}) {
  if (group.status === "ready") return null;
  const total = group.pageCount ?? "?";
  return (
    <span className="flex items-center gap-2" role="status">
      <span className="tabular-nums">
        {group.convertedPages} / {total} pages converted
      </span>
      {group.status === "converting" && (
        <>
          <Button onClick={onStop}>Stop converting</Button>
          {group.convertedPages > 0 && (
            <Button onClick={onResume} disabled={group.active.length >= 2}>
              {group.active.length >= 2 ? "Queued" : "Convert the rest"}
            </Button>
          )}
        </>
      )}
      {group.status !== "converting" && group.failed.length > 0 && <Button onClick={onRetry}>Retry conversion</Button>}
      {group.status !== "converting" && !group.failed.length && <Button onClick={onResume}>Convert the rest</Button>}
    </span>
  );
}

export function Reader(props: ReaderProps) {
  const params = useParams<{ documentId: string }>();
  const documentId = props.documentId ?? params.documentId;
  const api = props.api ?? readerApi;
  const mock = props.mock ?? isMock();
  const makeRuntime = props.createRuntimeFn ?? createRuntime;
  const pdfLoader = props.loadPdfFn ?? loadPdf;
  const { processors, details } = useLocalServerDiscovery();
  const ttsDetails = details[AUDIOREADER_TTS_PROCESSOR];
  const ttsFeature =
    processors.includes(AUDIOREADER_TTS_PROCESSOR) && !!ttsDetails?.available && (ttsDetails.voices?.length ?? 0) > 0;
  const voices = ttsDetails?.voices ?? [];
  const firstVoice = voices[0]?.id;

  /** Password of an encrypted PDF; kept in browser memory only, the server never stores it. */
  const [password, setPassword] = useState<string | undefined>(() => passwordFor(documentId));
  const [passwordWrong, setPasswordWrong] = useState(false);
  const [runtime, setRuntime] = useState<Runtime | null>(null);
  const [loadedRuntime, setLoadedRuntime] = useState<Runtime | null>(null);
  const [focusPage, setFocusPage] = useState(0);
  const [parts, setParts] = useState<ReadonlyMap<string, ManifestPart>>(new Map());
  const [pdf, setPdf] = useState<PdfDocLike | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [textStatus, setTextStatus] = useState<string | null>(null);
  const requested = useRef(new Set<string>());

  const focus = useMemo(() => ({ documentId, page: focusPage }), [documentId, focusPage]);
  const { documents, loading, stop, resume, retry } = useDocuments(!mock, { focus, password });
  const group = documents.find((g) => g.id === documentId);
  const completedKey = group?.completed.map((job) => job.job_id).join(",") ?? "";
  const firstCompleted = group?.completed[0]?.job_id;
  const encrypted = group?.encrypted ?? false;

  // One runtime (store + audio runner) per document; the viewport's page is what gets converted first.
  useEffect(() => {
    let cancelled = false;
    let created: Runtime | null = null;
    let unsubscribe: (() => void) | undefined;
    requested.current = new Set();
    setRuntime(null);
    setLoadedRuntime(null);
    setParts(new Map());
    setPdf(null);
    setLoadError(null);
    setFocusPage(0);
    makeRuntime(mock).then(
      (next) => {
        if (cancelled) return next.runner.dispose();
        created = next;
        unsubscribe = next.store.subscribe(() =>
          setFocusPage(Math.max(0, next.store.getSnapshot().viewport.currentPage - 1)),
        );
        setRuntime(next);
      },
      (err: unknown) => !cancelled && setLoadError(err instanceof Error ? err.message : String(err)),
    );
    return () => {
      cancelled = true;
      unsubscribe?.();
      created?.runner.dispose();
    };
    // The runtime is created once per mount/document.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documentId, mock]);

  // The pages each completed job converted.
  useEffect(() => {
    if (mock || !group) return;
    for (const job of group.completed) {
      if (requested.current.has(job.job_id)) continue;
      requested.current.add(job.job_id);
      api.part(job.job_id).then(
        (part) => setParts((current) => new Map(current).set(job.job_id, part)),
        (err: unknown) => setLoadError(err instanceof Error ? err.message : String(err)),
      );
    }
    // `completedKey` stands for the list of completed jobs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [completedKey, mock, api]);

  // The PDF is stored once; open it with the password for an encrypted one.
  useEffect(() => {
    if (mock || !firstCompleted || pdf) return;
    if (encrypted && password === undefined) return;
    let cancelled = false;
    pdfLoader(api.fileUrl(firstCompleted), password).then(
      (loaded) => !cancelled && setPdf(loaded),
      (err: unknown) => {
        if (cancelled) return;
        if (err instanceof Error && err.name === "PasswordException") {
          forgetPassword(documentId);
          setPassword(undefined);
          setPasswordWrong(true);
        } else setLoadError(err instanceof Error ? err.message : String(err));
      },
    );
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [firstCompleted, encrypted, password, mock]);

  const manifest = useMemo(
    () => (mock ? mockManifest : mergeParts((group?.completed ?? []).flatMap((job) => parts.get(job.job_id) ?? []))),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [mock, parts, completedKey],
  );
  const originalText = useMemo(() => (manifest ? documentText(manifest) : ""), [manifest]);
  const openOriginalText = () => {
    const tab = window.open("about:blank", "_blank");
    if (!tab) {
      setTextStatus("Allow pop-ups");
      return;
    }
    const url = URL.createObjectURL(new Blob([originalText], { type: "text/plain;charset=utf-8" }));
    tab.opener = null;
    tab.location.href = url;
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    setTextStatus("Opened");
  };

  // Hand the merged pages to the store: the first time it loads, later ones keep playback and position.
  useEffect(() => {
    if (!runtime || !manifest) return;
    if (loadedRuntime === runtime) runtime.store.setManifest(manifest);
    else {
      runtime.store.load(documentId, manifest);
      setLoadedRuntime(runtime);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runtime, manifest]);

  // Health may arrive after the document is loaded, so the default voice is applied separately.
  useEffect(() => {
    if (runtime && firstVoice) runtime.store.setPlayback({ voice: firstVoice });
  }, [runtime, firstVoice]);

  const submitPassword = (value: string) => {
    rememberPassword(documentId, value);
    setPasswordWrong(false);
    setPassword(value);
  };

  if (loadError) return <FailedPanel detail={loadError} />;
  if (!mock && !loading && !group) return <FailedPanel detail="Document not found." />;
  if (!mock && group && !group.completed.length) {
    if (group.status === "converting") {
      const running = currentJob(group);
      return <NotReadyPanel detail={running?.message || "The first pages are being analyzed."} />;
    }
    return <FailedPanel detail={group.failed[0]?.error ?? "Processing was cancelled."} />;
  }
  if (!mock && encrypted && password === undefined)
    return <PasswordPrompt wrong={passwordWrong} onSubmit={submitPassword} />;
  if (!runtime || !manifest || loadedRuntime !== runtime || (!mock && !pdf)) return <LoadingPanel />;

  const tts = ttsFeature || mock;
  return (
    <div className="flex h-[calc(100dvh-9rem)] min-h-96 flex-col overflow-hidden rounded-lg border-2 border-neutral-200 bg-white">
      {/* Reserved notice row: keeps layout stable whether or not audio is available. */}
      <div className="flex min-h-10 shrink-0 items-center gap-2 border-b-2 border-neutral-200 px-4 text-sm">
        <h1 className="truncate font-bold">{manifest.title}</h1>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <FocusCurrent store={runtime.store} />
          <ZoomControls store={runtime.store} />
          <button
            type="button"
            className="h-8 rounded-md border border-neutral-200 bg-white px-2 text-xs font-bold text-neutral-600 hover:border-neutral-400 hover:text-blue-500 focus-visible:outline-2 focus-visible:outline-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
            onClick={openOriginalText}
            disabled={!originalText}
            aria-label="Open original document text"
          >
            {textStatus ?? "Open raw text"}
          </button>
        </div>
        {group && (
          <ConversionStatus
            group={group}
            onStop={() => void stop(documentId)}
            onResume={() => resume(documentId)}
            onRetry={() => void retry(group)}
          />
        )}
        {!tts && (
          <span
            className="ml-auto flex items-center gap-1 rounded-md border-2 border-amber-500 bg-amber-50 px-2 py-0.5"
            role="status"
          >
            <ExclamationTriangleIcon className="size-4" aria-hidden /> Audio unavailable – the speech engine is not
            available. Reading still works.
          </span>
        )}
        <PlaybackErrorNotice runtime={runtime} />
      </div>
      <PdfStage
        manifest={manifest}
        pdf={pdf}
        store={runtime.store}
        runner={runtime.runner}
        converting={group?.status === "converting"}
      />
      <PlayerControls store={runtime.store} runner={runtime.runner} voices={voices} ttsAvailable={tts} />
    </div>
  );
}

function LoadingPanel() {
  return (
    <div className={`${panel} border-neutral-500 bg-neutral-100`} role="status">
      <span className="font-bold">Loading document…</span>
      <div className="h-2 overflow-hidden rounded bg-neutral-200">
        <div className="h-full w-1/3 bg-blue-500 motion-safe:animate-pulse" />
      </div>
    </div>
  );
}

function NotReadyPanel({ detail }: { detail: string }) {
  return (
    <div className={`${panel} border-amber-500 bg-amber-50`} role="alert">
      <span className="flex items-center gap-2 font-bold">
        <ExclamationTriangleIcon className="size-5" aria-hidden /> Document is not ready yet
      </span>
      <p className="text-sm">{detail}</p>
      <Link href={AUDIOREADER_PATH} className="font-bold text-blue-500 underline">
        Back to library
      </Link>
    </div>
  );
}

function FailedPanel({ detail }: { detail: string }) {
  return (
    <div className={`${panel} border-red-500 bg-red-50`} role="alert">
      <span className="flex items-center gap-2 font-bold text-red-700">
        <ExclamationTriangleIcon className="size-5" aria-hidden /> Could not open the document
      </span>
      <p className="font-mono text-sm break-words">{detail}</p>
      <Link href={AUDIOREADER_PATH} className="font-bold text-blue-500 underline">
        Back to library
      </Link>
    </div>
  );
}
