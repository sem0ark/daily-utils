import json
import statistics
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.audioreader.contracts import COORD_MAX

_RASTER_DPI = 250
_MIN_EXTENT = 0.01  # keeps x0<x1 / y0<y1 after clamping


def _clamp(value: float) -> float:
    return max(0.0, min(COORD_MAX, value))


def normalize_bbox(
    x0: float, y0: float, x1: float, y1: float, width: float, height: float
) -> list[float]:
    """Scale a point-space rect to [0,1000]; guarantees a non-degenerate box."""
    sx, sy = COORD_MAX / width, COORD_MAX / height
    nx0, ny0 = _clamp(min(x0, x1) * sx), _clamp(min(y0, y1) * sy)
    nx1, ny1 = _clamp(max(x0, x1) * sx), _clamp(max(y0, y1) * sy)
    if nx1 - nx0 < _MIN_EXTENT:
        nx0, nx1 = (
            (nx0, nx0 + _MIN_EXTENT)
            if nx0 + _MIN_EXTENT <= COORD_MAX
            else (COORD_MAX - _MIN_EXTENT, COORD_MAX)
        )
    if ny1 - ny0 < _MIN_EXTENT:
        ny0, ny1 = (
            (ny0, ny0 + _MIN_EXTENT)
            if ny0 + _MIN_EXTENT <= COORD_MAX
            else (COORD_MAX - _MIN_EXTENT, COORD_MAX)
        )
    return [round(nx0, 3), round(ny0, 3), round(nx1, 3), round(ny1, 3)]


def open_pdf(path: Path, password: str | None = None) -> Any:
    """Open a PDF; a password-protected file is only ever decrypted in memory."""
    import pymupdf

    document = pymupdf.open(path)
    if document.needs_pass and not (password and document.authenticate(password)):
        document.close()
        raise ValueError("Invalid encrypted PDF password")
    return document


def page_sizes(document: Any) -> list[tuple[float, float]]:
    return [(float(page.rect.width), float(page.rect.height)) for page in document]


def rasterize(
    document: Any,
    out_dir: Path,
    dpi: int = _RASTER_DPI,
    on_page: Callable[[int, int], None] | None = None,
    pages: range | None = None,
) -> list[Path]:
    """Render ``pages`` (default all) to ``out_dir/NNN.png``; NNN is the 1-based page number.

    A page that is already rendered is reused, so a retried or overlapping chunk is cheap.
    """
    import pymupdf

    out_dir.mkdir(parents=True, exist_ok=True)
    zoom = dpi / 72.0
    wanted = pages if pages is not None else range(len(document))
    paths: list[Path] = []
    for done, page_index in enumerate(wanted, start=1):
        path = out_dir / f"{page_index + 1:03d}.png"
        if not path.is_file():
            pix = document[page_index].get_pixmap(
                matrix=pymupdf.Matrix(zoom, zoom), alpha=False
            )
            tmp = path.with_name(path.name + ".tmp")
            pix.save(tmp, output="png")
            tmp.replace(path)
        paths.append(path)
        if on_page:
            on_page(done, len(wanted))
    return paths


def _split_word(text: str, x0: float, x1: float) -> list[tuple[str, float, float]]:
    """Split on any whitespace (incl. NBSP) so tokens match ``str.split()`` of spoken_text."""
    tokens = text.split()
    if len(tokens) <= 1:
        return [(tokens[0], x0, x1)] if tokens else []
    total = sum(len(t) for t in tokens) + (len(tokens) - 1)
    out, pos = [], 0
    for t in tokens:
        a = x0 + (x1 - x0) * pos / total
        pos += len(t)
        b = x0 + (x1 - x0) * pos / total
        pos += 1
        out.append((t, a, b))
    return out


def _span_index(page: Any) -> list[tuple[Any, float, bool]]:
    spans = []
    for b in page.get_text("dict")["blocks"]:
        if b.get("type") != 0:
            continue
        for line in b["lines"]:
            for s in line["spans"]:
                spans.append((s["bbox"], float(s["size"]), bool(s["flags"] & 16)))
    return spans


def _span_at(
    spans: list[tuple[Any, float, bool]], center_x: float, center_y: float
) -> tuple[float, bool] | None:
    for (x0, y0, x1, y1), size, bold in spans:
        if x0 - 0.5 <= center_x <= x1 + 0.5 and y0 - 0.5 <= center_y <= y1 + 0.5:
            return size, bold
    return None


def _extract_page_words(page: Any) -> dict[str, Any]:
    width, height = float(page.rect.width), float(page.rect.height)
    spans = _span_index(page)
    raw = page.get_text("words")  # x0,y0,x1,y1,text,block,line,word
    words: list[dict[str, Any]] = []
    counters: dict[tuple[int, int], int] = {}
    for x0, y0, x1, y1, text, block, line, _w in raw:
        hit = _span_at(spans, (x0 + x1) / 2, (y0 + y1) / 2)
        size = hit[0] if hit else max(y1 - y0, 1.0)
        bold = hit[1] if hit else False
        for tok, a, b in _split_word(text, x0, x1):
            key = (block, line)
            idx = counters.get(key, 0)
            counters[key] = idx + 1
            words.append(
                {
                    "text": tok,
                    "bbox": normalize_bbox(a, y0, b, y1, width, height),
                    "block": block,
                    "line": line,
                    "word": idx,
                    "size": round(size, 2),
                    "bold": bold,
                }
            )
    return {"width_pt": width, "height_pt": height, "words": words}


def extract_anchors(
    document: Any,
    on_page: Callable[[int, int], None] | None = None,
    pages: range | None = None,
) -> dict[str, Any]:
    wanted = pages if pages is not None else range(len(document))
    entries = []
    for done, page_index in enumerate(wanted, start=1):
        entry = _extract_page_words(document[page_index])
        entries.append({"index": page_index, **entry})
        if on_page:
            on_page(done, len(wanted))
    return {"pages": entries}


def _median_word_size(anchors: dict[str, Any]) -> float:
    sizes = [w["size"] for p in anchors["pages"] for w in p["words"]]
    return statistics.median(sizes) if sizes else 0.0


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
