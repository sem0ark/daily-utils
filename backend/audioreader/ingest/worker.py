import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

from backend.audioreader.ingest import (
    align,
    cleanup,
    finalize,
    formulas,
    hybrid,
    native,
    normalize,
    ocr,
    pdf,
)
from backend.audioreader.settings import INGEST_MODES, OCR_INGEST_MODES

_LOG = logging.getLogger("pdfar.ingest")

# (stage, start, weight) -- docs/contracts.md section 2
_STAGES = [
    ("rasterize", 0.0, 0.05),
    ("ocr", 0.05, 0.70),
    ("align", 0.75, 0.05),
    ("formulas", 0.80, 0.15),
    ("finalize", 0.95, 0.05),
]
_WEIGHTS = {name: (start, w) for name, start, w in _STAGES}
_CANCEL_GRACE_S = 3.0


class _Cancelled(BaseException):
    pass


class Reporter:
    def __init__(self, out=None) -> None:
        self.out = out if out is not None else sys.stdout
        self.last = 0.0

    def emit(self, obj: dict[str, Any]) -> None:
        self.out.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.out.flush()

    def progress(self, stage: str, frac: float = 0.0) -> None:
        start, weight = _WEIGHTS[stage]
        value = round(
            min(1.0, max(self.last, start + weight * min(max(frac, 0.0), 1.0))), 4
        )
        self.last = value
        self.emit({"type": "progress", "stage": stage, "progress": value})


def _handle_sigterm(signal_number: int, frame: Any) -> None:
    # A long native call (Metal) may defer the exception: hard-exit as a backstop.
    timer = threading.Timer(_CANCEL_GRACE_S, lambda: os._exit(143))
    timer.daemon = True
    timer.start()
    raise _Cancelled


def _install_sigterm() -> None:
    signal.signal(signal.SIGTERM, _handle_sigterm)


def _stage_delay() -> None:
    """Test hook: lets tests cancel mid-run deterministically."""
    delay = float(os.environ.get("PDFAR_INGEST_STAGE_DELAY", "0") or 0)
    if delay > 0:
        time.sleep(delay)


def _title(document_dir: Path, doc) -> str:
    try:
        meta = json.loads((document_dir / "document.json").read_text(encoding="utf-8"))
        if isinstance(meta.get("title"), str) and meta["title"].strip():
            return meta["title"].strip()
    except (OSError, ValueError):
        pass
    t = (doc.metadata or {}).get("title") or ""
    return t.strip() or document_dir.name or "Untitled"


def parse_pages(value: str, page_count: int) -> range:
    """``START-END`` (0-based, END exclusive) as a range inside the document."""
    try:
        start, end = (int(part) for part in value.split("-"))
    except ValueError as error:
        raise ValueError(f"bad --pages {value!r}; expected START-END") from error
    if not 0 <= start < end <= page_count:
        raise ValueError(f"pages {start}-{end} outside the {page_count}-page document")
    return range(start, end)


def _references_open_before(doc, start: int, body_size: float) -> bool:
    """Whether a bibliography is open when page ``start`` begins, read from native text.

    Walks back from the previous page and stops at the first page that opens or closes it,
    so a late chunk of a long book only reads the pages it needs.
    """
    for page_index in range(start - 1, -1, -1):
        anchors = pdf.extract_anchors(doc, pages=range(page_index, page_index + 1))
        drafts = native.build_drafts(anchors, body_size=body_size)
        state = cleanup.references_open_at_end(drafts[0])
        if state is not None:
            return state
    return False


def _run(
    document_dir: Path,
    mode: str,
    rep: Reporter,
    password: str | None = None,
    pages: str | None = None,
    formula_cache: Path | None = None,
) -> tuple[int, range]:
    source = document_dir / "source.pdf"
    if not source.is_file():
        raise FileNotFoundError("source.pdf not found")
    meta: dict[str, Any] = {"mode": mode}

    doc = pdf.open_pdf(source, password)
    try:
        page_count = len(doc)
        span = parse_pages(pages, page_count) if pages else range(page_count)
        meta["pages"] = [span.start, span.stop]
        all_sizes = pdf.page_sizes(doc)
        sizes = all_sizes[span.start : span.stop]
        rep.progress("rasterize", 0.0)
        pngs: list[Path] = []
        if mode in OCR_INGEST_MODES:
            pngs = pdf.rasterize(
                doc,
                document_dir / "pages",
                on_page=lambda i, n: rep.progress("rasterize", i / n),
                pages=span,
            )
        _stage_delay()
        rep.progress("rasterize", 1.0)

        anchors = pdf.extract_anchors(doc, pages=span)
        title = _title(document_dir, doc)
        skip_references = os.environ.get("PDFAR_SPEAK_REFERENCES") != "1"
        in_references = False
        if skip_references and span.start > 0:
            in_references = _references_open_before(
                doc, span.start, pdf._median_word_size(anchors)
            )
    finally:
        doc.close()

    speaker: formulas._FormulaSpeaker | None = None
    if mode in OCR_INGEST_MODES:
        rep.progress("ocr", 0.0)
        engine = ocr._OcrEngine()
        started = time.perf_counter()
        blocks = ocr.run_ocr(
            pngs,
            document_dir / "ocr",
            engine=engine,
            on_page=lambda i, n: rep.progress("ocr", i / n),
            first_page=span.start,
        )
        meta["ocr"] = {
            "model": engine.model_id,
            "seconds_total": round(time.perf_counter() - started, 1),
            "page_seconds": engine.page_seconds,
            "peak_gb": engine.peak_gb,
        }
        _stage_delay()
        rep.progress("align", 0.0)
        fallback = native.build_drafts(anchors)
        if mode == "hybrid":
            drafts, meta["hybrid"] = hybrid.merge_document(
                blocks, anchors["pages"], fallback
            )
            meta["ocr"]["native_fallback_pages"] = meta["hybrid"]["native_pages"]
        else:
            drafts, failed = align.align_document(blocks, anchors["pages"], fallback)
            meta["ocr"]["native_fallback_pages"] = failed
        rep.progress("align", 1.0)
    else:
        rep.progress("ocr", 0.0)
        drafts = native.build_drafts(anchors)
        _stage_delay()
        rep.progress("ocr", 1.0)
        rep.progress("align", 1.0)

    rep.progress("formulas", 0.0)
    cfg = formulas.azure_config_from_env()
    cache = None
    if cfg is not None and mode in OCR_INGEST_MODES:
        speaker = formulas.AzureFormulaSpeaker(cfg)
        if formula_cache is not None:
            cache = formulas.FormulaCache(formula_cache, cfg.deployment)
    stats = formulas.apply_formulas(
        drafts,
        speaker,
        on_progress=lambda i, n: rep.progress("formulas", i / n),
        cache=cache,
    )
    meta["formulas"] = stats.as_meta()
    meta["cleanup"] = cleanup.clean_drafts(
        drafts,
        skip_references=skip_references,
        skip_graphics=os.environ.get("PDFAR_SPEAK_GRAPHICS") != "1",
        in_references=in_references,
    )
    meta["normalize"] = normalize.normalize_drafts(drafts).as_meta()
    _stage_delay()
    rep.progress("formulas", 1.0)

    rep.progress("finalize", 0.0)
    manifest = finalize.assemble_manifest(
        document_dir.name,
        title,
        sizes,
        drafts,
        first_page=span.start,
        all_page_sizes=all_sizes,
    )
    out_dir = finalize.part_dir(document_dir, span.start, span.stop)
    pdf.write_json(out_dir / "ingest_meta.json", meta)
    finalize.write_manifest(document_dir, manifest)
    rep.progress("finalize", 1.0)
    return manifest.page_count, span


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.audioreader.ingest")
    ap.add_argument("--document-dir", required=True, type=Path)
    ap.add_argument(
        "--mode",
        choices=list(INGEST_MODES),
        default=os.environ.get("INGEST_MODE", "mlx"),
    )
    ap.add_argument(
        "--pages",
        help="convert only START-END (0-based, END exclusive); default is the whole document",
    )
    ap.add_argument(
        "--formula-cache",
        type=Path,
        help="file that keeps the LLM's spoken formulas across documents and runs",
    )
    ap.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the PDF password from the first line of stdin (never from argv)",
    )
    args = ap.parse_args(argv)
    password = (
        (sys.stdin.readline().rstrip("\n") or None) if args.password_stdin else None
    )

    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )
    rep = Reporter(sys.stdout)
    sys.stdout = (
        sys.stderr
    )  # stray prints from libraries must never corrupt the JSON-lines channel
    _install_sigterm()
    try:
        page_count, span = _run(
            args.document_dir,
            args.mode,
            rep,
            password,
            args.pages,
            args.formula_cache,
        )
    except _Cancelled:
        _LOG.info("cancelled")
        return 143
    except Exception as exc:  # noqa: BLE001 - CLI must report any stage failure
        _LOG.exception("ingest failed")  # traceback only; no document text or secrets
        rep.emit(
            {
                "type": "error",
                "message": f"{type(exc).__name__}: {exc}"[:500],
                "retryable": False,
            }
        )
        return 1
    rep.emit(
        {"type": "done", "page_count": page_count, "pages": [span.start, span.stop]}
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
