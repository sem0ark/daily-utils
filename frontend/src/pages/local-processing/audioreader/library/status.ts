import type { IngestStage } from "../contracts";

export const STAGE_LABELS: Record<IngestStage, string> = {
  queued: "Queued",
  rasterize: "Rendering pages",
  ocr: "Recognizing text",
  align: "Aligning words",
  formulas: "Reading formulas",
  finalize: "Finishing",
};

export const stageLabel = (stage: IngestStage | null) => (stage ? STAGE_LABELS[stage] : "Starting");

/** Job progress is already 0..100. */
export const percent = (progress: number) => Math.round(Math.min(100, Math.max(0, progress)));

/** Share of a document's pages that are converted, 0..100. */
export const convertedPercent = (converted: number, pageCount: number | null) =>
  pageCount ? percent((converted / pageCount) * 100) : 0;
