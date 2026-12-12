export type JobStatus = "pending" | "processing" | "completed" | "failed" | "cancelled";

/** Pending or processing: the job can still change. */
export const isJobActive = (status: JobStatus | "idle") => status === "pending" || status === "processing";

export interface LocalVoice {
  id: string;
  label: string;
  lang: string;
}

/** Per-processor health details; a processor reports only when it is loaded. */
export interface LocalServerDetails {
  audioreader?: { ingest: boolean; formulas: boolean };
  "audioreader-tts"?: { available: boolean; voices: LocalVoice[] };
}

export interface LocalServerHealthResponse {
  status: string;
  processors: string[];
  details?: LocalServerDetails;
}

export interface JobPart {
  id: string;
  status: string;
}

export interface JobStatusResponse {
  job_id: string;
  processor: string;
  file_name: string;
  created_at: string;
  status: JobStatus;
  progress: number;
  pages_completed: number;
  total_pages: number;
  message: string;
  error: string | null;
  result_files: string[];
  meta: object;
  parts: JobPart[];
}

export interface JobArtifact {
  name: string;
  file_name: string;
  url: string;
}

export interface JobArtifactsResponse {
  files: JobArtifact[];
}

export type LocalJobHistoryEntry = JobStatusResponse;

export interface JobResultResponse {
  pages: string[];
}
