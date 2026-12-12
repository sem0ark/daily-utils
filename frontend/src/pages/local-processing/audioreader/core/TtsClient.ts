import { localApi } from "../../local-server/api";
import type { JobStatus } from "../../local-server/types";
import { AUDIOREADER_TTS_PROCESSOR } from "../contracts";
import type { Span, TtsJob, TtsPrioritize, TtsRequestCreate, TtsState } from "../contracts";

/** Runner-side view of one element of the server's job `parts`. */
export interface TtsElementStatus {
  element_id: string;
  status: TtsState;
  duration_samples: number | null;
  /** Present for ready elements inside the prioritized window only. */
  spans: Span[] | null;
  error: string | null;
}

/** Runner-side view of a TTS job. */
export interface TtsRequestStatus {
  request_id: string;
  /** State of the prioritized window (focus, lookahead, backward neighbours). */
  status: TtsState;
  avg_render_seconds: number | null;
  avg_audio_seconds: number | null;
  elements: TtsElementStatus[];
}

/** Network seam of the runner: HTTP in the app, a fake in tests. */
export interface TtsClient {
  createRequest(body: TtsRequestCreate): Promise<TtsRequestStatus>;
  getStatus(requestId: string): Promise<TtsRequestStatus>;
  prioritize(requestId: string, body: TtsPrioritize): Promise<TtsRequestStatus>;
  cancel(requestId: string): Promise<void>;
  fetchAudio(requestId: string, elementId: string): Promise<Blob>;
}

const WINDOW_STATE: Record<JobStatus, TtsState> = {
  pending: "queued",
  processing: "rendering",
  completed: "ready",
  failed: "failed",
  cancelled: "failed",
};

/** The one place where the shared job protocol is mapped onto the runner model. */
export function toRequestStatus(job: TtsJob): TtsRequestStatus {
  return {
    request_id: job.job_id,
    status: WINDOW_STATE[job.status],
    avg_render_seconds: job.meta.avg_render_seconds ?? null,
    avg_audio_seconds: job.meta.avg_audio_seconds ?? null,
    elements: job.parts.map((part) => ({
      element_id: part.id,
      status: part.status,
      duration_samples: part.duration_samples ?? null,
      spans: part.spans ?? null,
      error: part.error ?? null,
    })),
  };
}

export class HttpTtsClient implements TtsClient {
  async createRequest(body: TtsRequestCreate): Promise<TtsRequestStatus> {
    return toRequestStatus(await localApi.createJob<TtsJob>(AUDIOREADER_TTS_PROCESSOR, body));
  }

  async getStatus(requestId: string): Promise<TtsRequestStatus> {
    return toRequestStatus(await localApi.pollJob<TtsJob>(requestId));
  }

  async prioritize(requestId: string, body: TtsPrioritize): Promise<TtsRequestStatus> {
    return toRequestStatus(await localApi.updateJob<TtsJob>(requestId, body));
  }

  cancel(requestId: string): Promise<void> {
    return localApi.deleteJob(requestId);
  }

  fetchAudio(requestId: string, elementId: string): Promise<Blob> {
    return localApi.getArtifact(requestId, `${elementId}.wav`);
  }
}
