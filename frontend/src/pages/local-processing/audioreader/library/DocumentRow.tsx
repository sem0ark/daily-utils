import { useState } from "react";
import { Link } from "wouter";
import {
  ArrowPathIcon,
  CheckCircleIcon,
  ExclamationTriangleIcon,
  NoSymbolIcon,
  PlayIcon,
  StopIcon,
  TrashIcon,
} from "@heroicons/react/24/outline";
import { currentJob, type DocumentGroup } from "../api/documentGroups";
import { readerPath } from "../paths";
import { buttonClass, dangerButtonClass, errorPanelClass, primaryButtonClass } from "../ui";
import { convertedPercent, percent, stageLabel } from "./status";

export interface DocumentRowProps {
  group: DocumentGroup;
  /** Stop converting (the converted pages are kept). */
  onStop: (id: string) => void;
  /** Convert the rest of a stopped document. */
  onResume: (id: string) => void;
  onDelete: (id: string) => void;
  onRetry: (group: DocumentGroup) => void;
  /** The document was stopped by the user: auto-continue is off for it. */
  paused?: boolean;
  /** Server-side actions are unavailable while the local service is down. */
  disabled?: boolean;
  /** Initial state of the delete confirmation (for tests). */
  confirmingDelete?: boolean;
}

function Progress({ group }: { group: DocumentGroup }) {
  const pct = convertedPercent(group.convertedPages, group.pageCount);
  const running = currentJob(group);
  return (
    <div className="flex flex-col gap-1">
      <div className="flex justify-between gap-2 text-sm text-neutral-600">
        <span>
          {group.convertedPages > 0 ? "Ready to read: " : "Preparing: "}
          <span className="tabular-nums">
            {group.convertedPages}
            {group.pageCount != null && ` / ${group.pageCount}`}
          </span>{" "}
          pages
        </span>
        {running && (
          <span className="tabular-nums">{`${stageLabel(running.meta.stage)} ${percent(running.progress)}%`}</span>
        )}
      </div>
      <div
        role="progressbar"
        aria-label={`Converted pages of ${group.title}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        className="h-2 w-full overflow-hidden rounded-full bg-neutral-200"
      >
        <div className="h-full bg-blue-500 transition-[width] duration-200 ease-out" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function Body({ group, paused }: { group: DocumentGroup; paused: boolean }) {
  const failure = group.failed[0];
  const failurePanel = failure && (
    <div role="alert" className={`flex items-start gap-2 ${errorPanelClass}`}>
      <ExclamationTriangleIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span className="min-w-0 break-words">Analysis failed: {failure.error ?? "unknown error"}</span>
    </div>
  );
  switch (group.status) {
    case "converting":
      return <Progress group={group} />;
    case "partial":
      return (
        <div className="flex flex-col gap-1">
          <Progress group={group} />
          {failurePanel}
          {!failure && paused && <p className="text-sm text-neutral-600">Stopped. The rest is not converted.</p>}
        </div>
      );
    case "ready":
      return (
        <p className="flex items-center gap-1 text-sm text-neutral-600">
          <CheckCircleIcon className="size-4 text-neutral-500" aria-hidden />
          <span>Ready</span>
          {group.pageCount != null && <span className="tabular-nums">{`· ${group.pageCount} pages`}</span>}
        </p>
      );
    case "failed":
      return failurePanel;
    case "cancelled":
      return (
        <p className="flex items-center gap-1 text-sm text-neutral-600">
          <NoSymbolIcon className="size-4" aria-hidden />
          <span>Cancelled. Processing stopped; nothing was kept. Upload the file again to retry.</span>
        </p>
      );
  }
}

export function DocumentRow({
  group,
  onStop,
  onResume,
  onDelete,
  onRetry,
  paused = false,
  disabled = false,
  confirmingDelete = false,
}: DocumentRowProps) {
  const [confirming, setConfirming] = useState(confirmingDelete);
  const { title } = group;
  const canRead = group.convertedPages > 0;
  const unfinished = group.status === "partial" && !group.failed.length;

  return (
    <li
      className="flex min-h-24 flex-col gap-2 border-b border-neutral-200 p-3 last:border-b-0 sm:flex-row sm:items-center"
      data-status={group.status}
    >
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <h3 className="truncate font-bold" title={title}>
          {title}
        </h3>
        <Body group={group} paused={paused} />
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {canRead && (
          <Link href={readerPath(group.id)} className={primaryButtonClass}>
            Read
          </Link>
        )}
        {group.status === "converting" && (
          <button
            type="button"
            className={buttonClass}
            onClick={() => onStop(group.id)}
            disabled={disabled}
            aria-label={`Stop converting ${title}`}
          >
            <StopIcon className="size-4" aria-hidden />
            Stop
          </button>
        )}
        {unfinished && paused && (
          <button
            type="button"
            className={buttonClass}
            onClick={() => onResume(group.id)}
            disabled={disabled}
            aria-label={`Convert the rest of ${title}`}
          >
            <PlayIcon className="size-4" aria-hidden />
            Convert the rest
          </button>
        )}
        {group.failed.length > 0 && (
          <button
            type="button"
            className={buttonClass}
            onClick={() => onRetry(group)}
            disabled={disabled}
            aria-label={`Retry ${title}`}
          >
            <ArrowPathIcon className="size-4" aria-hidden />
            Retry
          </button>
        )}
        {confirming ? (
          <>
            <button
              type="button"
              className={dangerButtonClass}
              onClick={() => {
                setConfirming(false);
                onDelete(group.id);
              }}
              disabled={disabled}
              aria-label={`Confirm delete ${title}`}
            >
              Delete permanently
            </button>
            <button type="button" className={buttonClass} onClick={() => setConfirming(false)}>
              Keep
            </button>
          </>
        ) : (
          <button
            type="button"
            className={buttonClass}
            onClick={() => setConfirming(true)}
            disabled={disabled}
            aria-label={`Delete ${title}`}
          >
            <TrashIcon className="size-4" aria-hidden />
          </button>
        )}
      </div>
    </li>
  );
}
