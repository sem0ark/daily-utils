import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LOCAL_SERVER_URL, LocalServerError } from "../../local-server/api";
import type { TtsJob } from "../contracts";
import { HttpTtsClient, toRequestStatus } from "./TtsClient";

const JOBS = `${LOCAL_SERVER_URL}/v1/jobs`;
const fixture = (name: string) => readFileSync(new URL(`../contracts/fixtures/${name}`, import.meta.url), "utf8");

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

afterEach(() => vi.unstubAllGlobals());

describe("toRequestStatus", () => {
  it("maps job status and parts onto the runner model", () => {
    const status = toRequestStatus(JSON.parse(fixture("tts_status.json")) as TtsJob);
    expect(status).toMatchObject({
      request_id: "job_0123456789ab",
      status: "rendering",
      avg_render_seconds: 0.8,
      avg_audio_seconds: 3.2,
    });
    expect(status.elements.map((e) => [e.element_id, e.status, e.duration_samples])).toEqual([
      ["p0001_e001", "ready", 60000],
      ["p0001_e014", "ready", 96000],
      ["p0001_e015", "rendering", null],
    ]);
    expect(status.elements[0].spans).toHaveLength(2);
    expect(status.elements[2]).toMatchObject({ spans: null, error: null });
  });

  it("maps window states", () => {
    const job = JSON.parse(fixture("tts_status.json")) as TtsJob;
    const state = (s: TtsJob["status"]) => toRequestStatus({ ...job, status: s }).status;
    expect([state("pending"), state("completed"), state("failed"), state("cancelled")]).toEqual([
      "queued",
      "ready",
      "failed",
      "failed",
    ]);
  });
});

describe("HttpTtsClient", () => {
  it("creates a JSON job of the tts processor", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(JSON.parse(fixture("tts_status.json")), 202));
    vi.stubGlobal("fetch", fetchMock);
    const { params } = JSON.parse(fixture("tts_request.json"));
    const status = await new HttpTtsClient().createRequest(params);
    const [url, init] = fetchMock.mock.calls[0];
    expect([url, init.method, JSON.parse(init.body)]).toEqual([JOBS, "POST", { processor: "audioreader-tts", params }]);
    expect(status.request_id).toBe("job_0123456789ab");
  });

  it("patches, polls, deletes and downloads on the job routes", async () => {
    const job = JSON.parse(fixture("tts_status.json"));
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(job))
      .mockResolvedValueOnce(jsonResponse(job))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response("wav", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const client = new HttpTtsClient();
    await client.prioritize("j1", { focus_element_id: "el_1", lookahead: 6 });
    await client.getStatus("j1");
    await client.cancel("j1");
    const blob = await client.fetchAudio("j1", "el_1");
    expect(fetchMock.mock.calls.map(([url, init]) => [url, init?.method])).toEqual([
      [`${JOBS}/j1`, "PATCH"],
      [`${JOBS}/j1`, undefined],
      [`${JOBS}/j1`, "DELETE"],
      [`${JOBS}/j1/result/el_1.wav`, undefined],
    ]);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ params: { focus_element_id: "el_1", lookahead: 6 } });
    expect(await blob.text()).toBe("wav");
  });

  it("maps HTTP errors to LocalServerError with the server detail", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "TTS unavailable" }, 503)));
    await expect(new HttpTtsClient().getStatus("x")).rejects.toMatchObject({ status: 503, detail: "TTS unavailable" });
  });

  it("falls back to the status line for non-JSON errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response("oops", { status: 500, statusText: "Server Error" })),
    );
    await expect(new HttpTtsClient().getStatus("x")).rejects.toThrow("500 Server Error");
  });

  it("reports an unreachable server as status 0", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const error = await new HttpTtsClient().getStatus("x").catch((e) => e);
    expect(error).toBeInstanceOf(LocalServerError);
    expect(error.status).toBe(0);
  });
});
