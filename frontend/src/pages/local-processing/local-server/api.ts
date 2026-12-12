import type { JobArtifactsResponse, JobResultResponse, JobStatusResponse, LocalServerHealthResponse } from "./types";

export const LOCAL_SERVER_URL = (import.meta.env.VITE_LOCAL_SERVER_URL || "http://127.0.0.1:8888").replace(/\/$/, "");

/** Failed local-server request; `status` 0 means the server was unreachable. */
export class LocalServerError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "LocalServerError";
    this.status = status;
    this.detail = detail;
  }
}

async function parseError(response: Response): Promise<never> {
  let detail = `${response.status} ${response.statusText}`.trim();
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") detail = body.detail;
  } catch {
    // Keep the HTTP status when the server did not return JSON.
  }
  throw new LocalServerError(response.status, detail);
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${LOCAL_SERVER_URL}${path}`, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new LocalServerError(0, error instanceof Error ? error.message : "Local server unreachable");
  }
  if (!response.ok) await parseError(response);
  return response;
}

const jsonInit = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const localApi = {
  async getHealth(signal?: AbortSignal): Promise<LocalServerHealthResponse | null> {
    try {
      const response = await fetch(`${LOCAL_SERVER_URL}/health`, { signal });
      if (!response.ok) return null;
      return (await response.json()) as LocalServerHealthResponse;
    } catch {
      return null;
    }
  },

  async submitJob<Job extends JobStatusResponse = JobStatusResponse>(
    file: File,
    processor: string,
    password?: string,
    signal?: AbortSignal,
    fields: Record<string, string> = {},
  ): Promise<Job> {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("processor", processor);
    if (password) formData.append("password", password);
    for (const [name, value] of Object.entries(fields)) formData.append(name, value);
    const response = await send("/v1/jobs", { method: "POST", body: formData, signal });
    return (await response.json()) as Job;
  },

  /** JSON job (no upload); `params` are processor specific. */
  async createJob<Job extends JobStatusResponse>(processor: string, params: unknown): Promise<Job> {
    return (await (await send("/v1/jobs", jsonInit("POST", { processor, params }))).json()) as Job;
  },

  async updateJob<Job extends JobStatusResponse>(jobId: string, params: unknown): Promise<Job> {
    return (await (await send(`/v1/jobs/${jobId}`, jsonInit("PATCH", { params }))).json()) as Job;
  },

  async pollJob<Job extends JobStatusResponse = JobStatusResponse>(jobId: string, signal?: AbortSignal): Promise<Job> {
    return (await (await send(`/v1/jobs/${jobId}`, { signal })).json()) as Job;
  },

  async listJobs<Job extends JobStatusResponse = JobStatusResponse>(
    processor: string,
    signal?: AbortSignal,
  ): Promise<Job[]> {
    return (await (await send(`/v1/jobs?processor=${encodeURIComponent(processor)}`, { signal })).json()) as Job[];
  },

  async getResult(jobId: string, signal?: AbortSignal): Promise<string[]> {
    const data = (await (await send(`/v1/jobs/${jobId}/result`, { signal })).json()) as JobResultResponse;
    return data.pages;
  },

  async getArtifacts(jobId: string, signal?: AbortSignal): Promise<JobArtifactsResponse> {
    return (await (await send(`/v1/jobs/${jobId}/result`, { signal })).json()) as JobArtifactsResponse;
  },

  /** Absolute URL of a result file, for pdf.js and other consumers that fetch on their own. */
  resultUrl: (jobId: string, fileName: string) =>
    `${LOCAL_SERVER_URL}/v1/jobs/${jobId}/result/${encodeURIComponent(fileName)}`,

  async getArtifact(jobId: string, fileName: string, signal?: AbortSignal): Promise<Blob> {
    return (await send(`/v1/jobs/${jobId}/result/${encodeURIComponent(fileName)}`, { signal })).blob();
  },

  /** Cancels an active job; removes a finished one together with its files. */
  async deleteJob(jobId: string): Promise<void> {
    await send(`/v1/jobs/${jobId}`, { method: "DELETE" });
  },
};
