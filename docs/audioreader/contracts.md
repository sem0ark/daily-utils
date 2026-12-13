# Communication Contracts

> **Part of daily-utils.** The audioreader is two processors of the shared local API (`python -m backend.main audioreader audioreader-tts`, port 8888) and speaks the shared job protocol (`/v1/jobs`). Backend: `backend/audioreader/` (`ingest_processor.py`, `tts_processor.py`, models in `contracts.py`). Frontend mirror and golden fixtures: `frontend/src/pages/local-processing/audioreader/contracts/`; the backend validates copies of the same fixtures in `backend/tests/audioreader/contract_fixtures/`. Where later sections still mention `backend/…` paths, `/api`, `:8890`, `documents` or `tts/requests` routes, they describe the earlier standalone layout; sections 1-3 are current.

## 1. Manifest (one per ingest job: `GET /v1/jobs/{job_id}/result/manifest.json`)

A document is converted by several ingest jobs, one page range each (§2.1). A job's manifest covers only its pages:

`Manifest{schema_version:1, document_id, title, page_count, first_page, end_page, page_sizes[[w,h]], pages[Page]}` → `Page{index (0-based), width_pt, height_pt, elements[Element]}` → `Element{id, type, bbox, text, spoken_text, words[Word]}`, `Word{text, bbox}`.

`page_count` and `page_sizes` describe the **whole** document (so a client can lay out pages nothing has converted yet); `pages` holds `[first_page, end_page)` (0-based, end exclusive). The client merges the manifests of a document's completed jobs (frontend `core/manifestMerge.ts`): pages no job has converted are `pending` placeholders with no elements.

Invariants are enforced by the backend and frontend contract tests and relied on by ingest, reader, and TTS code:

1. `bbox = [x0,y0,x1,y1]` floats in `[0,1000]`, origin top-left, y down, relative to the page; `x0<x1`, `y0<y1`.
2. `elements` order within a page is reading order; page order is document order. Element ids are unique per document and independent of which chunks were converted or in what order: `p<page>_e<n>` with a 1-based page number and a per-page counter (`p0012_e003`).
3. `type ∈ {text, header, table, formula}`.
4. `spoken_text` is non-empty for every element (empty-speech elements are dropped from the manifest).
5. `words` is either empty or satisfies `len(spoken_text.split()) == len(words)` and `words[i]` is the box of the i-th whitespace token. Empty ⇒ element-level highlight only. `formula` and `table` always have empty `words`; text elements containing inline math, scanned pages without a text layer, and failed alignments also have empty `words`.

## 2. Job protocol (shared by all local processors)

Status JSON of every job (`GET /v1/jobs/{id}`, items of `GET /v1/jobs?processor=X` newest first, response of `POST /v1/jobs`, `PATCH`):
`{job_id, processor, file_name, created_at, status, progress (0-100), pages_completed, total_pages, message, error, result_files[], meta{}, parts[]}`.
`status` is `pending | processing | completed | failed | cancelled`.

| Route | Meaning |
| --- | --- |
| `POST /v1/jobs` | multipart (`file`, `processor`, optional `password`) **or** `application/json` `{processor, params}`; `202` + status. |
| `PATCH /v1/jobs/{id}` | `{params}` for processors with mutable parameters; `405` otherwise. |
| `GET /v1/jobs/{id}/result/{file}` | One result file, with HTTP `Range`, media type by suffix, `inline` (`?download=true` for attachment). Served as soon as that file is ready, even while the job is still running; `409` if not ready yet. |
| `DELETE /v1/jobs/{id}` | Active job: cancel (`status` becomes `cancelled`). Finished, failed or cancelled job: remove it and its files. `204`. |
| `GET /health` | `{status, processors[], details{processor: {...}}}`. |

### 2.1 Processor `audioreader` (document ingest)
- **First job** (upload): `.pdf` or password-protected `.pdf.enc` (+ `password`), optional form field `pages=START-END`. `415` not a PDF, `413` too large, `400` password missing or wrong. The upload is stored as received (still encrypted) as `source.pdf`; the password is checked at upload and handed to the worker over stdin only. The first job's id is the **document id**.
- **Later jobs** (JSON, no upload): `{processor: "audioreader", params: {document_id, pages: [start, end], password?}}`. `404` unknown document, `400` range outside the document or wrong/missing password, `422` missing or malformed `pages`. Encrypted documents need the password again on every job (the server never keeps it).
- `pages` are 0-based, end exclusive. The server cuts a range at the document end and absorbs a tail shorter than 10 pages (`MIN_CHUNK_PAGES`), because page furniture (running headers, page numbers) is found by repetition and needs a few pages. The frontend asks for 10-page chunks and keeps one running and one queued job per document.
- `meta = {document_id, pages: [start, end], title, stage: queued|rasterize|ocr|align|formulas|finalize|null, page_count, encrypted}`; `message` is the stage; `progress` is monotonic within the job.
- `completed` means these pages are ready: `result_files = ["manifest.json", "source.pdf"]` (`source.pdf` supports `Range` for pdf.js, and is the same file for every job of the document).
- Storage: `data/documents/<document id>/{document.json, source.pdf, jobs/<job id>.json, parts/<start>-<end>/manifest.json}`. Deleting a job removes its record and part; the document directory goes with its last job. Cancelling a running job leaves no part (the manifest is written last).
- Jobs survive restarts; one that was running is restored as `failed` with `error: "interrupted"` and the client requests the range again.
- Cross-page cleanup per chunk: page furniture is detected inside the chunk; whether a bibliography is open at the chunk's first page is found by reading native text backwards from the previous page (`worker._references_open_before`).
- `health.details.audioreader = {ingest, formulas}` (ingest runtime importable; Azure formula speaker configured).

### 2.2 Processor `audioreader-tts` (reading session, JSON job, mutable)
- Create: `POST /v1/jobs` `{processor: "audioreader-tts", params: TtsRequestCreate}` where `TtsRequestCreate = {document_id (= ingest job_id), voice, speed (0.25-4), start_element_id, lookahead (1-32, default 4), elements[{id, type, spoken_text}]}` (the whole document in reading order). Errors: `404` unknown document/start element, `409` document not ready, `422` unknown voice, duplicate ids or invalid body, `503` TTS unavailable.
- Status: `status` describes the prioritized window (`pending` queued, `processing` rendering, `completed` window ready, `failed`); `meta = {voice, speed, sample_rate, focus_element_id, lookahead, avg_render_seconds, avg_audio_seconds}`; `parts` has one entry per element `{id, status: queued|rendering|ready|failed, duration_samples?, spans? (ready elements inside the window), error?}`.
- `PATCH` `{params: {focus_element_id, lookahead?}}`: the location moved. Paragraphs already rendered or cached in the new window are `ready` in the response itself. `404` unknown element.
- Audio: `GET /v1/jobs/{id}/result/{element_id}.wav` (`audio/wav`, `Range`, `409` unless that element is `ready`, `404` if evicted).
- `DELETE` ends the session. Deleting the ingest job also ends its sessions.
- `health.details["audioreader-tts"] = {available, voices[{id, label, lang}]}`.

## 3. TTS semantics (browser ↔ API, plain HTTP; the job routes of 2.2)

### 3.1 Semantics (normative)

- **Window and priority:** the *window* is `focus`, the next `lookahead` elements, then the 2 elements before `focus`. Render order is exactly that: focus first, forward lookahead, then backward neighbours. Nothing outside the window is rendered. `PATCH` re-computes the window; a paragraph that is `rendering` finishes, everything else is re-ordered. When several requests exist, the most recently touched one is served first.
- **Request `status`** describes the window: `failed` if the focus element failed; `ready` when no window element is `queued`/`rendering`; `rendering` if some are ready/rendering; else `queued`. Per-element `status` is authoritative: outside the window an element is `queued` even if its file exists (it is adopted from the cache as soon as the window reaches it).
- **Spans:** `Span{element_id, word_index|null, start_sample, end_sample}` as before, but **relative to the start of that element's own file** (sample 0 = first sample of the paragraph), end exclusive. Text/header elements yield one span per whitespace token (`word_index` = token position, punctuation attaches to its word); formula/table elements yield exactly one span with `word_index: null` covering the file. Spans are ordered, non-overlapping, and lie inside `duration_samples`. `spans` is sent only for `ready` elements inside the window (the client keeps what it has seen); `duration_samples` is sent for every ready element. Client word fallback is unchanged: use `element.words[word_index]` if it exists, else highlight the element.
- **Cache key:** `sha256([version, provider, voice, speed to 2 decimals, element type, spoken_text])`. Same key ⇒ same file, across requests and documents. Files live in `data/tts-cache/<key>.wav` + `<key>.json` (duration and spans; written last, marks the entry complete), are swept at startup and every 20 renders (TTL `PDFAR_TTS_CACHE_TTL`, budget `PDFAR_TTS_CACHE_MAX_MB`, oldest first) and are never swept while an active request references them.
- **Failure:** a provider error marks only that element `failed` with `error`; other elements continue. A failed element is not retried inside its request; the client creates a new request (Retry).
- **Speed/voice change** = new request (new keys); the old request is deleted. Returning to a previously used speed/voice is served from the cache.
- **Statistics:** `avg_render_seconds` / `avg_audio_seconds` are rolling means over the last 20 rendered paragraphs. The UI sizes `lookahead = clamp(ceil(avg_render/avg_audio) + 2, 3, 12)` (default 4 before data) and sends it with the next `POST`/`PATCH`.

### 3.2 Playback (client)

```text
poll       120 ms while the current paragraph has no clip, 400 ms while the window fills, none when the window is ready;
           exponential back-off 250 ms … 4 s on errors, "connection lost" after 5 consecutive failures; 404 ⇒ request lost, re-create.
prefetch   ready files of focus-2 … focus+3 are fetched into preloaded <audio> clips (blob URLs); at most 24 clips are kept.
hand-off   clip.ended → next clip.play() immediately (near gapless), then PATCH the new focus.
clock      activeSample = round(clip.currentTime · 24000); binary-search the paragraph's spans; in a gap keep the previous span.
jump       clip already held ⇒ play at once (no request); else PATCH and wait for ready.
```

## 4. Ingest worker protocol (API → `python -m backend.ingest.worker`)

Invocation: `python -m backend.audioreader.ingest.worker --document-dir data/documents/<id> --mode {mlx|hybrid|native} [--pages START-END] [--password-stdin]` with env from `config.py`. Input: `source.pdf`. Output files are listed in `architecture.md §2`. Stdout is **JSON lines only** (logs go to stderr):

```json
{"type":"progress","stage":"ocr","progress":0.35}
{"type":"done","page_count":120,"pages":[0,20]}
{"type":"error","message":"…","retryable":false}
```

`progress` is the monotonic overall value (stage weights in §2). Exit code 0 only after `done`; any other exit ⇒ API marks `FAILED` using the last `error` message or `worker exited with code N`. Cancel = `SIGTERM`; the worker must exit within 5 s and leave no part manifest. `native` mode skips OCR/Azure: PyMuPDF text blocks/words only (element-level `text`/`header` guessed from font size; no formulas/tables). It is both the CI/dev mode and the fallback for machines without MLX.

Intermediate formats, listed so stages are independently testable: `anchors.json` = `{pages:[{index,width_pt,height_pt,words:[{text,bbox,block,line,word}]}]}` (boxes already in `[0,1000]`); `ocr/NNN.json` = `{blocks:[{type,bbox,text}]}` (DeepSeek-OCR grounding already parsed; `type ∈ text|header|table|formula|figure`; figures are dropped).

## 5. TTS provider interface (Python, inside `backend/tts`)

```python
class SpeechStreamProvider(Protocol):
    sample_rate: int  # 24000
    def voices(self) -> list[Voice]: ...
    def synthesize(self, segments: list[Segment], voice: str, speed: float) -> AsyncIterator[AudioSegmentResult]: ...

@dataclass
class AudioSegmentResult:  # one per segment
    element_id: str
    pcm: bytes                      # int16le mono, provider rate already converted to 24 kHz
    words: list[tuple[int, int, int]]  # (word_index, start_sample, end_sample) relative to this segment's pcm
```

The scheduler calls `synthesize` with exactly one segment per paragraph; `render.py` turns the result into relative spans (§3.1), `cache.py` stores WAV + metadata. Providers run inside the API process (`TTS_PROVIDER=fake|kokoro`, kokoro imported lazily; `provider_available` backs `/health` `features.tts`). `fake.py` (deterministic tone, 3 words/s) is mandatory so tests need no model. A second real provider is added by implementing the Protocol and registering it in `provider.py`.

## 6. Frontend internal interfaces (`modules/reader-core`, no React imports)

```ts
interface PlaybackState {
  status: "idle" | "connecting" | "streaming" | "paused" | "ended" | "error";
  activeElementId: string | null;
  activeWordIndex: number | null;
  speed: number; voice: string;
  error: { message: string; retryable: boolean } | null;
}
interface ViewportState { zoom: number /*0.5–3*/; fit: "width" | "page" | "custom"; currentPage: number }
interface DocumentState {
  documentId: string | null;
  manifest: Manifest | null;
  readElementIds: ReadonlySet<string>;
  playback: PlaybackState;
  viewport: ViewportState;
}

class DocumentStore {                       // external store; immutable snapshots, new object per change
  subscribe(listener: () => void): () => void;
  getSnapshot(): DocumentState;
  load(documentId: string, manifest: Manifest): void;
  setViewport(patch: Partial<ViewportState>): void;
  setPlayback(patch: Partial<PlaybackState>): void;
  setRead(ids: ReadonlySet<string>): void;
  lookup(elementId: string): { page: number; element: PageElement; indexInDocument: number } | null; // O(1)
}

interface TtsClient {                        // HTTP wrapper, faked in tests
  createRequest(body: TtsRequestCreate): Promise<TtsRequestStatus>;
  getStatus(requestId: string): Promise<TtsRequestStatus>;
  prioritize(requestId: string, body: TtsPrioritize): Promise<TtsRequestStatus>;
  cancel(requestId: string): Promise<void>;
  fetchAudio(requestId: string, elementId: string): Promise<Blob>;
}
interface Clip {                             // one paragraph's <audio>, faked in tests
  readonly currentTime: number; onEnded: () => void;
  play(): Promise<void>; pause(): void; seek(seconds: number): void; dispose(): void;
}

class AudioSessionRunner {
  constructor(deps: { store: DocumentStore; client: TtsClient; createClip: (audio: Blob) => Clip; raf?: (cb: () => void) => number });
  play(elementId?: string): void;            // default: active element, else first element
  pause(): void; resume(): void; stop(): void;
  seekToElement(elementId: string): void;    // held clip ⇒ instant; else PATCH focus
  setSpeed(speed: number): void; setVoice(voice: string): void;   // new request from active element
  dispose(): void;
}
```

Runner state machine: `idle → connecting → streaming ⇄ paused → ended`, any → `error` (`connecting` = waiting for the current paragraph's file; errors are retryable by calling `play()`, which creates a new request). Mutations of `DocumentStore` only through the runner (playback/read) and UI (viewport). The UI never touches `TtsClient`/`Clip`.

React binding in `common/hooks.tsx`: `useStoreSelector(store, selector, isEqual?)` over `useSyncExternalStore`; the overlay selects `activeElementId`, `activeWordIndex`, `readElementIds`; the page canvas selects `zoom`/`fit`.

## 7. Local-server client (frontend `modules/local-server`)

`LocalServerProvider` calls `/health` on mount and every 15 s (and on `online` events) and exposes `{status: "unknown"|"available"|"unavailable", features}`; unavailable ⇒ non-blocking amber notice with setup text (`make api-dev`). `useDocuments()` lists and polls active documents (1 s while any is `PROCESSING`, stops otherwise); `uploadDocument(file)`, `cancelDocument(id)`, `deleteDocument(id)`; errors surface as typed `LocalServerError{status, detail}` and never discard the selected file.
