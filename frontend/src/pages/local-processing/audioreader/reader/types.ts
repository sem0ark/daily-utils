/** Reader-facing aliases of the real reader-core types (docs/contracts.md section 6). */
import type { AudioSessionRunner, DocumentStore } from "../core";

export type { DocumentState, PlaybackState, ViewportState } from "../core";
export type ReaderStore = Pick<
  DocumentStore,
  "subscribe" | "getSnapshot" | "load" | "setManifest" | "setViewport" | "setPlayback" | "setRead" | "lookup"
>;
export type ReaderRunner = Pick<
  AudioSessionRunner,
  "play" | "pause" | "resume" | "stop" | "seekToElement" | "setSpeed" | "setVoice" | "dispose"
>;

export const ZOOM_MIN = 0.5;
export const ZOOM_MAX = 3;
export const SPEEDS = [0.75, 1, 1.25, 1.5, 1.75, 2] as const;
