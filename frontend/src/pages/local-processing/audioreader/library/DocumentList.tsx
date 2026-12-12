import type { DocumentGroup } from "../api/documentGroups";
import { isPaused } from "../api/sessionState";
import { DocumentRow, type DocumentRowProps } from "./DocumentRow";

type Handlers = Pick<DocumentRowProps, "onStop" | "onResume" | "onDelete" | "onRetry" | "disabled">;

export function DocumentList({
  documents,
  loading,
  ...handlers
}: { documents: readonly DocumentGroup[]; loading: boolean } & Handlers) {
  return (
    <div className="max-h-[32rem] min-h-24 overflow-y-auto rounded-lg border-2 border-neutral-500 bg-neutral-100">
      {documents.length === 0 ? (
        <p className="flex min-h-24 items-center justify-center p-4 text-neutral-500">
          {loading ? "Loading documents…" : "No documents yet. Upload a PDF to get started."}
        </p>
      ) : (
        <ul>
          {documents.map((group) => (
            <DocumentRow key={group.id} group={group} paused={isPaused(group.id)} {...handlers} />
          ))}
        </ul>
      )}
    </div>
  );
}
