import { useCallback, useState } from "react";
import { ArrowPathIcon, ExclamationTriangleIcon } from "@heroicons/react/24/outline";
import clsx from "clsx";
import { FileUpload } from "../../../../common/FileUpload";
import { Button } from "../../../../common/components/buttons";
import { LocalServerError } from "../../local-server/api";
import { useLocalServerDiscovery } from "../../local-server/localServerContext";
import { LocalProcessorNotice } from "../../LocalProcessorNotice";
import { useDocuments } from "../api/useDocuments";
import type { DocumentGroup } from "../api/documentGroups";
import { AUDIOREADER_PROCESSOR, AUDIOREADER_TTS_PROCESSOR } from "../contracts";
import { DocumentList } from "./DocumentList";
import { ServerNotice } from "./ServerNotice";

const messageOf = (e: unknown) =>
  e instanceof LocalServerError ? (e.status === 0 ? "Local server unreachable." : e.detail) : String(e);

export function LibraryPage() {
  const { isAvailable, processors, details } = useLocalServerDiscovery();
  const enabled = isAvailable && processors.includes(AUDIOREADER_PROCESSOR);
  const features = {
    ingest: details.audioreader?.ingest ?? false,
    tts: processors.includes(AUDIOREADER_TTS_PROCESSOR) && (details["audioreader-tts"]?.available ?? false),
  };

  /** File chosen for upload; kept across failures so retry never asks again. */
  const [pending, setPending] = useState<File | null>(null);
  /** Password for `.pdf.enc` files; only sent with the upload, never stored. */
  const [password, setPassword] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const { documents, loading, error, upload, stop, resume, retry, remove } = useDocuments(enabled, { password });

  const doUpload = useCallback(
    async (file: File) => {
      setPending(file);
      setUploading(true);
      setUploadError(null);
      try {
        await upload(file, password || undefined);
        setPending(null);
      } catch (e) {
        setUploadError(messageOf(e));
      } finally {
        setUploading(false);
      }
    },
    [upload, password],
  );

  const act = useCallback(async (fn: () => Promise<unknown>) => {
    setActionError(null);
    try {
      await fn();
    } catch (e) {
      setActionError(messageOf(e));
    }
  }, []);

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-col gap-6">
      <p className="text-neutral-600">
        Analyze a PDF on this machine, then read it aloud with synchronized word highlights.
      </p>
      <LocalProcessorNotice processor={AUDIOREADER_PROCESSOR} />
      {enabled && <ServerNotice features={features} />}

      <FileUpload
        allowedFileTypes={["application/pdf", ".pdf", ".pdf.enc"]}
        onFileUpload={(selected) => {
          for (const file of selected) void doUpload(file);
        }}
        className={clsx((uploading || !enabled) && "pointer-events-none opacity-50")}
      />

      {enabled && (
        <input
          type="password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          placeholder="Password for .pdf.enc files (optional)"
          aria-label="Password for encrypted PDF files"
          autoComplete="off"
          className="h-10 rounded-lg border-2 border-neutral-200 bg-neutral-100 p-2"
        />
      )}

      {/* Reserved status line: no layout shift when upload state changes. */}
      <div className="min-h-12" aria-live="polite">
        {uploading && pending && (
          <p className="flex items-center gap-2 text-sm text-neutral-600">
            <ArrowPathIcon className="size-4 animate-spin" aria-hidden />
            <span className="truncate">Uploading {pending.name}…</span>
          </p>
        )}
        {!uploading && uploadError && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-lg border-2 border-red-500 bg-red-50 p-2 text-sm text-red-800"
          >
            <ExclamationTriangleIcon className="size-4 shrink-0" aria-hidden />
            <span className="min-w-0 flex-1 break-words">Upload failed: {uploadError}</span>
            {pending && (
              <Button onClick={() => void doUpload(pending)} disabled={!enabled}>
                Retry
              </Button>
            )}
          </div>
        )}
      </div>

      {(error || actionError) && enabled && (
        <div role="alert" className="rounded-lg border-2 border-red-500 bg-red-50 p-2 text-sm text-red-800">
          {actionError ?? `Could not refresh documents: ${messageOf(error)}`}
        </div>
      )}

      <section aria-label="Documents" className="flex flex-col gap-2">
        <h2 className="text-xl font-bold">Documents</h2>
        <DocumentList
          documents={documents}
          loading={loading}
          disabled={!enabled}
          onStop={(id) => void act(() => stop(id))}
          onResume={resume}
          onDelete={(id) => void act(() => remove(id))}
          onRetry={(group: DocumentGroup) => void act(() => retry(group))}
        />
      </section>
    </div>
  );
}
