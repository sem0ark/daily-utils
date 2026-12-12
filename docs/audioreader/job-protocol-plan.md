# Plan: audioreader on the shared `/v1/jobs` protocol, plus file streaming

Status: implemented (see `contracts.md` section 2). The decisions taken: two processors, polling only, `cancelled` is a real status, and no aliases or compatibility routes remain.

## 1. Answer

Yes. The job protocol already covers most of what the audioreader does (upload, queue, progress, cancel, result files). Four additions are needed, and streaming is only one of them:

1. **Streaming and progressive results**: results readable while the job is still running, with HTTP `Range`, inline media types and a content type per file.
2. **JSON-created jobs**: a job created from a JSON body (parameters, no upload), needed by TTS.
3. **Mutable parameters**: `PATCH /v1/jobs/{id}`, needed to move the TTS look-ahead window.
4. **Persistent and shared state**: jobs that survive restarts, and result files that several jobs can share (the audio cache).

## 2. The existing language (what stays)

| Route | Meaning today |
| --- | --- |
| `POST /v1/jobs` (multipart: `file`, `processor`, `password`) | create a job from an upload |
| `GET /v1/jobs?processor=` | list jobs of a processor |
| `GET /v1/jobs/{id}` | status: `status` (pending, processing, completed, failed), `progress`, `pages_completed`, `total_pages`, `message`, `error`, `result_files` |
| `GET /v1/jobs/{id}/result` | JSON result (OCR pages or file list); `409` until completed |
| `GET /v1/jobs/{id}/result/{file}` | download one file (`FileResponse`, `application/octet-stream`, attachment) |
| `DELETE /v1/jobs/{id}` | cancel |
| `GET /health` | `processors[]` and `features` |

All existing processors and the frontend `useLocalJob` keep working unchanged. Every addition below is optional and backwards compatible.

## 3. Mapping

### 3.1 Document ingestion becomes processor `audioreader` (kind: ingest)

| Audioreader today | Job protocol |
| --- | --- |
| `POST /documents` (file, password) | `POST /v1/jobs` with `processor=audioreader` |
| `GET /documents`, `GET /documents/{id}` | `GET /v1/jobs?processor=audioreader`, `GET /v1/jobs/{id}` |
| `DocumentStatus` (PROCESSING, READY, FAILED, CANCELLED) | job `status` (processing, completed, failed; add `cancelled`) |
| stage and `progress` | job `message` carries the stage; `progress` stays 0-100 |
| `GET /documents/{id}/manifest`, `/file` | result files `manifest.json` and `source.pdf` |
| `POST /documents/{id}/cancel` | `DELETE /v1/jobs/{id}` while running |
| `DELETE /documents/{id}` (remove from disk) | `DELETE /v1/jobs/{id}?purge=true` (new flag), or `DELETE` on a finished job purges it |

`DocumentSummary` fields that are not in the job (title, page count) become optional `meta` on the job status.

### 3.2 TTS request becomes processor `audioreader-tts` (kind: JSON job)

| Audioreader today | Job protocol |
| --- | --- |
| `POST /tts/requests` (JSON) | `POST /v1/jobs` with `Content-Type: application/json` `{processor, params}` (addition 2) |
| `GET /tts/requests/{id}` (per-paragraph status) | `GET /v1/jobs/{id}`; per-paragraph status is the job's `parts[]` |
| `PATCH /tts/requests/{id}` (focus moved) | `PATCH /v1/jobs/{id}` `{params: {focus_element_id, lookahead}}` (addition 3) |
| `DELETE /tts/requests/{id}` | `DELETE /v1/jobs/{id}` |
| `GET .../audio/{element_id}` | `GET /v1/jobs/{id}/result/{part_id}.wav` with `Range` (addition 1) |

OCR already has the same shape in a weaker form: `pages` appended while the job runs. `parts` generalises that: a list of `{id, status, file?, duration?, spans?}` that grows or flips to `ready` while the job is still `processing`.

## 4. Additions in detail

### 4.1 Streaming and progressive results (the file-streaming ask)
- `GET /v1/jobs/{id}/result/{file}` returns the file as soon as that part is `ready`, even when the job is `processing`. The `409 Job not completed` applies only to a part that is not ready.
- Media type from the file suffix (`audio/wav`, `application/pdf`, `application/json`), `Content-Disposition: inline` unless `?download=1`.
- `Range` support: Starlette's `FileResponse` already serves `206` for ranges (checked in the installed version), so no custom streaming code is needed for finished files. Add `Accept-Ranges` and `Cache-Control: private, max-age` for immutable content-addressed files.
- True incremental streaming of a file that is still being written is **not** needed for the reader: TTS renders one short file per paragraph, and a file appears only when complete (atomic rename). Optional later: `StreamingResponse` or SSE for progress (`GET /v1/jobs/{id}/events`) to replace polling. Keep polling first, since the player already polls at 120-400 ms.
- Upload stays multipart with the existing size cap. The streamed read in `create_job` already writes chunk by chunk.

### 4.2 JSON jobs
`POST /v1/jobs` accepts either multipart (today) or `application/json`. The body is `{processor, params}`. Each processor declares its input kind (`file` or `json`) and a pydantic params model, so the router validates before enqueueing. Unknown params give `422`.

### 4.3 Mutable params and priority
`PATCH /v1/jobs/{id}` with a JSON body, allowed only for processors that declare `mutable=True`. The processor receives `update(job, params)`. For TTS this re-sorts the render window. Always answers with the status, which includes parts already ready, so a jump back to a cached paragraph has no extra round trip (current behaviour).

### 4.4 Persistence and shared results
- `JobStore` gets a repository interface. Default stays in-memory (file tools). The audioreader processor supplies a disk-backed store (`data/documents/<id>/meta.json`), so the library survives restarts. On start, running jobs are marked failed with `interrupted` (current behaviour).
- Result files are referenced by path, not copied. TTS parts point into the shared content-addressed cache (`data/tts-cache/<key>.wav`), pinned while a job references them. Same key means same file across jobs.
- `result_files` entries become objects `{name, url, media_type, size, ready}`. The current plain-name list is kept as `result_file_names` for the existing frontend.

### 4.5 Scheduling
The generic `ProcessorQueue` runs one FIFO per processor. TTS needs priority and cancellation inside one job, so `audioreader-tts` keeps its own `TtsScheduler` behind the `Processor` protocol (one logical worker that schedules internally). Ingest uses the queue with one worker and the existing subprocess runner, so MLX still lives in its own process.

## 5. Contract and code impact

- **New contract:** `contracts.py` loses `Document*` and `TtsRequest*` as separate shapes and gains a `JobStatus` superset (`parts`, `meta`, `result_files[]`). The TS mirror, golden fixtures and `docs/audioreader/contracts.md` change in one commit. This is a larger contract change than the route-prefix move.
- **Backend:** `features.py` router and `/v1/audioreader/*` routes are removed after a deprecation period. The audioreader becomes two processors in `PROCESSOR_FACTORIES`. `backend/api.py` gains the JSON create, PATCH and range/media-type handling, shared by all processors.
- **Frontend:** `audioreader/api/client.ts` switches to `localApi` job calls. `useDocuments` becomes a job-list hook (can reuse `useLocalJob` polling and `LocalJobList` for the library). `HttpTtsClient` uses the job routes. `/health` needs no change beyond `processors` containing both names.
- **Tests:** the existing e2e tests move to job routes. Add range-request, progressive-result, JSON-create and PATCH tests at the generic router level, and processor tests for each adapter.

## 6. Steps (each ends with tests green)

1. **Generic router additions** (no audioreader change): media types and inline/download, `Range` tests, per-file readiness, `result_files` objects with the legacy names kept.
2. **JSON jobs and PATCH** in the generic router with a processor-declared input kind and params model. Tests with a dummy processor.
3. **Persistent job repository** interface, in-memory default, disk-backed implementation.
4. **Ingest adapter**: `audioreader` processor over the existing `JobManager`, parity tests against `/v1/audioreader/documents`.
5. **TTS adapter**: `audioreader-tts` over `TtsScheduler` and the cache, parity tests (jump back, speed change, cancel, eviction).
6. **Contracts**: one commit with the Python model, TS mirror, fixtures and docs.
7. **Frontend switch** to the job client, then delete the old routes and the `features.py` router path.
8. **Smoke test** (`make smoke`) rewritten for the job routes, with fake TTS, then a manual run with Kokoro and a real PDF.

## 7. Risks and open questions

- **Semantics stretch:** a TTS request is closer to a session than a job (long-lived, repositioned by the user). The protocol handles it with `PATCH`, but the generic job list must not show hundreds of TTS jobs; filter by processor, or hide `audioreader-tts` from the history UI.
- **Retention:** a finished TTS job's files are cache entries with TTL. Define that a job's `result_files` can become `404` after eviction (the current behaviour) and that the cache pins files only while the job is not cancelled.
- **Cancelled state:** existing jobs use `failed` for cancel. Adding `cancelled` is a small change, but check `useLocalJob` for exhaustive status handling.
- **Purge semantics:** `DELETE` meaning both cancel and delete is ambiguous. Proposal: cancel while running, purge when finished, `?purge=true` forces it.
- **Security:** audio and PDF URLs are guessable only by random job id. Local-only binding and CORS are unchanged; decide whether `purge` and `PATCH` need the same local-origin rule.
- **Compatibility window:** keep `/v1/audioreader/*` until the frontend is switched (step 7), so each step stays shippable.

## 8. Decisions needed

1. Two processors (`audioreader`, `audioreader-tts`), or one processor with two job kinds?
2. Is the SSE events stream wanted now, or is polling enough for this stage?
3. Should `cancelled` become a real job status?
4. Remove `/v1/audioreader/*` at the end, or keep it as a thin alias?
