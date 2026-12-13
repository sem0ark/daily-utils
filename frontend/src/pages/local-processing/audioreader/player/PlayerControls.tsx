import { useMemo } from "react";
import {
  BackwardIcon,
  ForwardIcon,
  MagnifyingGlassMinusIcon,
  MagnifyingGlassPlusIcon,
  PauseIcon,
  PlayIcon,
} from "@heroicons/react/24/solid";
import { useStoreSelector } from "../useStoreSelector";
import type { LocalVoice } from "../../local-server/types";
import { useReaderShortcuts } from "../reader/shortcuts";
import { SPEEDS, ZOOM_MAX, ZOOM_MIN, type ReaderRunner, type ReaderStore } from "../reader/types";

interface Props {
  store: ReaderStore;
  runner: ReaderRunner;
  voices: LocalVoice[];
  ttsAvailable: boolean;
}

interface ZoomProps {
  store: ReaderStore;
}

interface FocusProps {
  store: ReaderStore;
}

const btn =
  "inline-flex size-10 shrink-0 items-center justify-center rounded-md border-2 border-neutral-500 text-sm font-bold hover:border-blue-500 focus-visible:outline-2 focus-visible:outline-blue-500 disabled:pointer-events-none disabled:opacity-50";
const field =
  "h-10 rounded-md border-2 border-neutral-500 bg-neutral-100 px-2 text-sm hover:border-blue-500 focus-visible:outline-2 focus-visible:outline-blue-500 disabled:opacity-50";

export function ZoomControls({ store }: ZoomProps) {
  const zoom = useStoreSelector(store, (s) => s.viewport.zoom);
  const fit = useStoreSelector(store, (s) => s.viewport.fit);
  const setZoom = (value: number) =>
    store.setViewport({ zoom: Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round(value * 100) / 100)), fit: "custom" });
  const step = (direction: 1 | -1) => setZoom(zoom + direction * 0.25);

  return (
    <div className="flex shrink-0 items-center gap-1">
      <button type="button" className="inline-flex size-8 items-center justify-center rounded-md border border-neutral-200 bg-white text-neutral-600 hover:border-neutral-400 hover:text-blue-500 focus-visible:outline-2 focus-visible:outline-blue-500 disabled:opacity-50" aria-label="Zoom out" title="Zoom out (-)" disabled={zoom <= ZOOM_MIN} onClick={() => step(-1)}>
        <MagnifyingGlassMinusIcon className="size-4" aria-hidden />
      </button>
      <span className="w-12 text-center text-xs tabular-nums text-neutral-600" aria-label="Zoom level">
        {Math.round(zoom * 100)}%
      </span>
      <button type="button" className="inline-flex size-8 items-center justify-center rounded-md border border-neutral-200 bg-white text-neutral-600 hover:border-neutral-400 hover:text-blue-500 focus-visible:outline-2 focus-visible:outline-blue-500 disabled:opacity-50" aria-label="Zoom in" title="Zoom in (+)" disabled={zoom >= ZOOM_MAX} onClick={() => step(1)}>
        <MagnifyingGlassPlusIcon className="size-4" aria-hidden />
      </button>
      <button
        type="button"
        className={`h-8 rounded-md border px-2 text-xs font-bold hover:border-neutral-400 hover:text-blue-500 focus-visible:outline-2 focus-visible:outline-blue-500 ${fit === "width" ? "border-blue-500 text-blue-500" : "border-neutral-200 bg-white text-neutral-600"}`}
        aria-pressed={fit === "width"}
        title="Fit width (0)"
        onClick={() => store.setViewport({ fit: "width" })}
      >
        Fit width
      </button>
    </div>
  );
}

export function FocusCurrent({ store }: FocusProps) {
  const activeId = useStoreSelector(store, (s) => s.playback.activeElementId);
  const focusCurrent = () => {
    if (!activeId) return;
    const target = document.querySelector<SVGElement>(`[data-target="${CSS.escape(activeId)}"]`);
    if (target) {
      target.scrollIntoView({ block: "center", behavior: "auto" });
      return;
    }
    const page = store.lookup(activeId)?.page;
    if (page !== undefined) store.setViewport({ currentPage: page + 1 });
  };

  return (
    <button
      type="button"
      className="h-8 rounded-md border border-neutral-200 bg-white px-2 text-xs font-bold text-neutral-600 hover:border-neutral-400 hover:text-blue-500 focus-visible:outline-2 focus-visible:outline-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
      aria-label="Focus current"
      title="Focus current page"
      disabled={!activeId}
      onClick={focusCurrent}
    >
      Focus current
    </button>
  );
}

export function PlayerControls({ store, runner, voices, ttsAvailable }: Props) {
  const status = useStoreSelector(store, (s) => s.playback.status);
  const speed = useStoreSelector(store, (s) => s.playback.speed);
  const voice = useStoreSelector(store, (s) => s.playback.voice);
  const activeId = useStoreSelector(store, (s) => s.playback.activeElementId);
  const zoom = useStoreSelector(store, (s) => s.viewport.zoom);
  const currentPage = useStoreSelector(store, (s) => s.viewport.currentPage);
  const manifest = useStoreSelector(store, (s) => s.manifest);

  const flat = useMemo(() => manifest?.pages.flatMap((p) => p.elements) ?? [], [manifest]);
  const index = activeId ? (store.lookup(activeId)?.indexInDocument ?? -1) : -1;
  const pageCount = manifest?.page_count ?? 0;
  const disabled = !ttsAvailable || flat.length === 0;
  const playing = status === "streaming";
  const connecting = status === "connecting";

  const togglePlay = () => {
    if (disabled || connecting) return;
    if (playing) runner.pause();
    else if (status === "paused") runner.resume();
    else runner.play();
  };
  const go = (delta: number) => {
    if (disabled) return;
    const target = flat[Math.max(0, Math.min(flat.length - 1, (index < 0 ? 0 : index) + (index < 0 ? 0 : delta)))];
    if (target) runner.seekToElement(target.id);
  };
  const setZoom = (z: number) =>
    store.setViewport({ zoom: Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round(z * 100) / 100)), fit: "custom" });
  const step = (dir: 1 | -1) => setZoom(zoom + dir * 0.25);
  const actions = useMemo(
    () => ({
      togglePlay,
      prev: () => go(-1),
      next: () => go(1),
      zoomIn: () => step(1),
      zoomOut: () => step(-1),
      fitWidth: () => store.setViewport({ fit: "width" }),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [status, index, flat, zoom, disabled, store, runner],
  );
  useReaderShortcuts(actions);

  const why = !ttsAvailable ? "Audio is unavailable: the speech engine is not available on the server." : undefined;
  return (
    <div
      role="toolbar"
      aria-label="Player controls"
      className="relative flex h-16 shrink-0 items-center justify-center gap-2 overflow-x-auto border-t-2 border-neutral-200 bg-neutral-50 px-4"
    >
      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          className={btn}
          aria-label="Previous element"
          title="Previous element (←)"
          disabled={disabled}
          onClick={() => go(-1)}
        >
          <BackwardIcon className="size-5" aria-hidden />
        </button>
        <button
          type="button"
          className={`${btn} border-blue-500 bg-blue-500 text-white hover:bg-blue-600`}
          aria-label={playing ? "Pause" : "Play"}
          title={why ?? `${playing ? "Pause" : "Play"} (Space)`}
          disabled={disabled || connecting}
          onClick={togglePlay}
        >
          {playing ? <PauseIcon className="size-6" aria-hidden /> : <PlayIcon className="size-6" aria-hidden />}
        </button>
        <button
          type="button"
          className={btn}
          aria-label="Next element"
          title="Next element (→)"
          disabled={disabled}
          onClick={() => go(1)}
        >
          <ForwardIcon className="size-5" aria-hidden />
        </button>
      </div>

      <label className="flex shrink-0 items-center gap-1 text-sm">
        <select
          className={field}
          value={speed}
          disabled={disabled}
          title={why}
          onChange={(e) => runner.setSpeed(Number(e.target.value))}
        >
          {SPEEDS.map((s) => (
            <option key={s} value={s}>
              {s}×
            </option>
          ))}
        </select>
      </label>
      <label className="flex shrink-0 items-center gap-1 text-sm">
        <select
          className={`${field} max-w-40`}
          value={voice}
          disabled={disabled || voices.length === 0}
          title={why}
          onChange={(e) => runner.setVoice(e.target.value)}
        >
          {voices.length === 0 && <option value="">{ttsAvailable ? "No voices" : "Unavailable"}</option>}
          {voices.map((v) => (
            <option key={v.id} value={v.id}>
              {v.label}
            </option>
          ))}
        </select>
      </label>

      <div className="absolute right-4 flex shrink-0 items-center gap-2">
        <span className="w-20 text-center text-sm tabular-nums" aria-label="Current page">
          {Math.max(1, currentPage)} / {pageCount}
        </span>
      </div>
    </div>
  );
}
