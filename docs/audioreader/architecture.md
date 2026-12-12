# Architecture

> **Integrated into daily-utils.** The audioreader is the `audioreader` feature of the shared local API (`python -m backend.main ... audioreader`, port 8888). Backend code: `backend/audioreader/` (imports `backend.audioreader.*`, settings in `settings.py`, golden fixtures in `backend/audioreader/contract_fixtures/`). All routes are under `/v1/audioreader`; the shared `GET /health` lists `audioreader` in `processors` and reports its capabilities in `features.audioreader`. Frontend: `frontend/src/pages/local-processing/audioreader/`. Paths and ports below that still say `backend/…`, `:8890` or `/api` refer to the standalone layout.


PDF audioreader uploads a PDF, analyses it locally once, then reads it aloud with synchronized word and formula highlighting. It runs on Apple Silicon. The frontend uses React 19, Vite, Tailwind 4, and pnpm; the backend uses FastAPI and uv with Python 3.11.

## 1. Processes and ports

```text
Browser (Vite :5173)
  │  REST  /api/*            (Vite proxy → :8890), incl. /api/tts/* paragraph files over plain HTTP
  ▼
API  :8890   backend.main    (FastAPI; owns documents, job queue, manifest, TTS scheduler + audio cache)
  │  spawns, 1 at a time
  ▼
Ingest worker (per document)
  python -m backend.ingest.worker
  exits when done → unified memory freed
```

- **API** owns documents, job queue, storage, manifest serving and TTS. Models are loaded lazily by the TTS provider on the first request, inside the API process (Kokoro runs on its own single worker thread so the event loop never blocks).
- **Ingest worker** is a short-lived child process, one per document, concurrency 1 (`asyncio.Queue` + `asyncio.create_subprocess_exec`). All VLM/OCR/Azure work happens in it; process exit returns all GPU memory.
- **TTS** lives in `backend/tts/` behind the `SpeechStreamProvider` interface (engine is swappable). There is no separate TTS server and no WebSocket: the browser asks for paragraph files over HTTP, the `TtsScheduler` renders them into a file cache (`data/tts-cache/`), and `<audio>` plays them.

| Env var | Default | Used by |
| :-- | :-- | :-- |
| `PDFAR_HOST` / `PDFAR_PORT` | `127.0.0.1` / `8890` | API |
| `PDFAR_TTS_CACHE_TTL` / `PDFAR_TTS_CACHE_MAX_MB` | `86400` s / `2048` | API (rendered paragraph files in `data/tts-cache/`) |
| `PDFAR_DATA_DIR` | `data` | API, worker |
| `PDFAR_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | API |
| `PDFAR_MAX_FILE_SIZE` | 400 MiB | API |
| `INGEST_MODE` | `hybrid` | API → worker (`native` \| `mlx` \| `hybrid`; anything else is rejected at startup) |
| `TTS_PROVIDER` | `kokoro` | API (`kokoro` \| `fake`; `/health` `features.tts` = provider usable: `fake` always, `kokoro` when the `tts` uv group is installed) |
| `MLX_OCR_MODEL` | `mlx-community/DeepSeek-OCR-2-bf16` | worker |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION` | unset | worker (formulas) |

Config is read in `backend/config.py` only. Secrets are never written to `data/` or logs.

## 2. Repository layout

```text
agents.md  style-system.md  Makefile  README.md
contracts/fixtures/          golden examples validated by both languages
docs/                        this folder
backend/                     importable as package `backend` (run with PYTHONPATH=..)
  main.py  api.py  config.py  jobs.py  storage.py  contracts.py
  ingest/   worker.py pdf.py ocr.py align.py formulas.py native.py
  tts/      provider.py kokoro.py fake.py render.py cache.py scheduler.py routes.py wav.py
frontend/src/
  main.tsx  App.tsx  index.css
  common/                    shared UI + hooks (Button, FileUpload, Card, useStoreSelector, …)
  modules/
    contracts/               TS mirror of backend/contracts.py (done)
    local-server/            REST client, LocalServerProvider, useDocuments (polling)
    reader-core/             vanilla TS, zero React imports
  pages/
    Layout.tsx  routes.tsx  ErrorBoundary.tsx
    library/                 upload + document list + ingest progress
    reader/                  PdfStage, HighlightOverlay, PlayerControls
data/                        runtime storage (gitignored)
```

Data layout per document: `data/documents/<document id>/{document.json, source.pdf, jobs/<job id>.json, pages/001.png, ocr/001.json, parts/<start>-<end>/{manifest.json, ingest_meta.json}}`. A document is converted by several ingest jobs, one page range each (see `contracts.md` §2.1); a part's `manifest.json` is written last via atomic rename, and its existence ⇔ that job's pages are ready. `pages/` and `ocr/` are per-page caches (named by 1-based page number) that make a retried or overlapping range cheap; they are deleted after each job for encrypted documents. The frontend groups a document's jobs, merges their manifests and keeps requesting the next 20-page chunk (the one under the reader first).

## 3. Data flow

1. **Upload** `POST /v1/audioreader/documents` → `202 DocumentSummary(PROCESSING, queued)`; frontend polls `GET /v1/audioreader/documents/{id}` (1 s while PROCESSING, polling stops otherwise).
2. **Ingest** worker: rasterize (250 DPI PNGs, OCR input only) → extract native word boxes → OCR (MLX DeepSeek-OCR v2, structured blocks with boxes) → align OCR blocks to native words → formula → spoken text (Azure, with rule-based fallback) → write manifest.
3. **Preview** frontend loads `GET /v1/audioreader/documents/{id}/file` into `pdfjs-dist` (vector, crisp at any zoom) and `GET .../manifest` into `DocumentStore`. Overlay is one SVG `viewBox="0 0 1000 1000"` per page, so zoom needs no coordinate math.
4. **Play** `AudioSessionRunner` sends `POST /v1/audioreader/tts/requests` with the manifest's `spoken_text` per element and the start element; the API answers with a request id and per-paragraph status. The runner polls `GET /v1/audioreader/tts/requests/{id}` (120 ms while the current paragraph is missing, 400 ms while the window fills, no polling once the window is ready, exponential back-off on errors), downloads ready WAV files into preloaded `<audio>` clips (3 ahead, 2 behind) and hands over on `ended`. A rAF clock resolves the active word from the paragraph's spans against `clip.currentTime`.
5. **Seek/click** a paragraph → if its clip is held locally it plays at once and a `PATCH` merely moves the server focus (no new request); otherwise `PATCH` makes it the first paragraph to render. Speed/voice change → new request (the old one is deleted); files already rendered at that speed/voice are reused from the cache.

## 4. Design decisions

| Topic | Decision | Why |
| :-- | :-- | :-- |
| Coordinate space | `[0,1000]` floats everywhere, origin top-left | Matches DeepSeek-OCR grounding and the SVG viewBox. |
| Sync timing | **Samples relative to the paragraph file** (`start_sample`/`end_sample`), not ms | No float drift; client derives time as `sample / 24000` and compares with `audio.currentTime`; no cross-paragraph timeline to keep consistent. |
| Audio unit | One WAV file per paragraph, cached by `sha256(provider, voice, speed, type, text)` | Revisits and speed switches reuse files; HTTP `Range` works for `<audio>`; no stream state. |
| Scheduling | Server renders the focus paragraph, then `lookahead` forward (sized by the UI from speed and measured render time), then 2 backward; the order is recomputed on every `PATCH` | Jumps are served first, finished work is never redone, cost is bounded. |
| Cache | `data/tts-cache/`, TTL (24 h since last use) and byte budget, pinned while a request references the file | Bounded disk, no per-document cleanup needed. |
| PDF display | `pdfjs-dist` renders the original PDF; PNGs are OCR input only | Vector zoom; no big image downloads. |
| Word highlight | Granular only when `element.words` is non-empty; else element box | Scanned PDFs, inline LaTeX and failed alignment degrade to element-level without a protocol change. |
| TTS transport | Plain HTTP request/status/file, synthesis in the API process | Removes the WebSocket relay, epochs, frame headers and backpressure; one process to run. |
| Python | Pinned `>=3.11,<3.12` | Required by the MLX dependency set. |
| Persistence | Files + `meta.json`, no SQLite | Keeps document jobs file-based; revisit if listing becomes slow. |
| Restart | Documents left `PROCESSING` at API start become `FAILED("interrupted")`; user re-uploads/retries | Keeps the queue stateless. |

### Speech normalization

`backend/ingest/normalize.py` runs in the worker right after the formula stage and before `finalize`. It is deterministic, idempotent and en-US only; `spoken_text` is rewritten while `Element.text` keeps the displayed original (no contract change needed). Order per whitespace token:

1. **Characters** (`clean_word`): drop soft hyphens / zero-width / NBSP, NFKC (ligatures), straighten quotes, drop footnote and citation markers (`[1]`, `*`, superscripts, `™`), drop bullets and punctuation-only tokens, spell standalone symbols (`&`, `%`, `+`, `=`, `/`, arrows, `×`).
2. **Abbreviation table** (`normalize_rules.ABBREVIATIONS`): `e.g.`, `i.e.`, `etc.`, `vs.`, `approx.`, `et al.`, titles (`Dr.` before a capitalized name, `Dr.`/`St.` as Drive/Street after an address), references (`Fig.`, `Sec.`, `No.` only before a digit), company suffixes, months. Each rule has contexts (`before_digit`, `before_capitalized`, `address_end`, ...); an expansion that can end a sentence keeps its period only when the next token starts a new sentence, so `Dr.`/`e.g.` never create false sentence ends. Ambiguous cases are listed at the top of `normalize_rules.py` and left unchanged.
3. **Numbers** (`spoken_numbers.py`): cardinals with separators, decimals, percent, currency (`$5 million`), ordinals, dates, times, versions (`v2.1`), `3.5x`, ranges, units (`5 GB`, `100ms`, `72°F`), years after prepositions, identifiers (`ISO 8601`) digit by digit.
4. **Compounds**: `context—they` becomes `context, they`; slash, snake_case, file names, paths, URLs (host plus first 3 segments), e-mails and flags are spelled (`dot`, `slash`, `dash dash`). Acronyms (`API`) and hyphenated words are left as they are.
5. **Box mapping**: every spoken token inherits the box of its source word. A source word that expands to n tokens has its box split into n horizontal strips proportional to token length (replicating would flicker the whole word per token); deleted words leave no box, so `len(words) == len(spoken_text.split())` always holds.

The LLM (Azure, `formulas.py`) is still used only for formulas and inline math; text with math-like leftovers is flagged (`needs_model`, counted in `ingest_meta.json["normalize"]`). Without a key only the deterministic passes run.

## 5. UX and style

All UI follows `style-system.md` / `frontend/style.md`: light neutral surfaces, blue for primary action/progress, red errors, amber for unavailable optional services (TTS or ingest down, Azure missing), every status paired with text/icon, spatial permanence (reserved regions for progress and the player bar), 48 px touch targets, reduced-motion respected, bounded scrolling lists. Reader-specific shortcuts are scoped away from inputs and documented beside the control: `Space` play/pause, `←`/`→` previous/next element, `+`/`-` zoom, `0` fit width. Highlight colors: active = blue-500 outline + tint; read = neutral tint; never colour-only (active box also gets a 2 px outline and `aria-current`).
