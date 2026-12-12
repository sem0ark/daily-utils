import { ExclamationTriangleIcon } from "@heroicons/react/24/outline";

/** Amber notice shown when the server runs but individual audioreader features are down. */
export function ServerNotice({ features }: { features: { ingest: boolean; tts: boolean } }) {
  if (features.ingest && features.tts) return null;
  const missing = [!features.ingest && "document analysis", !features.tts && "speech synthesis"].filter(Boolean);
  return (
    <div
      role="status"
      className="flex items-start gap-3 rounded-xl border-2 border-amber-200 bg-amber-50 p-4 text-amber-900"
    >
      <ExclamationTriangleIcon className="size-6 shrink-0 text-amber-500" aria-hidden />
      <div>
        <h2 className="font-semibold">Some features are unavailable</h2>
        <p className="text-sm">
          The local server is running but {missing.join(" and ")} is not reachable
          {!features.ingest && " (new uploads will fail)"}
          {!features.tts && " (reading aloud will fail)"}. Check the audioreader ingest and speech engine settings.
        </p>
      </div>
    </div>
  );
}
