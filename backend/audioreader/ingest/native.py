import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from backend.audioreader.contracts import COORD_MAX

HEADER_RATIO = 1.1  # size >= ratio * body median => header (plan says 1.2; 1.1 catches 12pt on 10.5pt)
HEADER_MAX_WORDS = 40
MARGIN_ZONE = 0.09  # top/bottom fraction of the page considered header/footer area
REPEAT_MIN_PAGES = 3
BULLET_RE = re.compile(r"^(?:[•◦▪▫●○■□‣⁃\-–—*]|\(?\d{1,3}[.)]|\(?[a-zA-Z][.)])$")
PAGE_NUMBER_RE = re.compile(
    r"^(?:page\s+)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?$|^[-–—]\s*\d{1,4}\s*[-–—]$",
    re.IGNORECASE,
)


@dataclass
class Line:
    words: list[dict[str, Any]]
    x0: float = 0.0
    y0: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    size: float = 0.0
    bold: bool = False
    order: int = 0
    paragraph: list[dict[str, Any]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(w["text"] for w in self.words)

    @property
    def height(self) -> float:
        return self.y1 - self.y0


def bbox_union(boxes: list[list[float]]) -> list[float]:
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def _build_lines(words: list[dict[str, Any]]) -> list[Line]:
    """Group words by native (block, line) keeping first-seen order = stream reading order."""
    groups: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for w in words:
        groups.setdefault((w["block"], w["line"]), []).append(w)
    lines: list[Line] = []
    for order, ws in enumerate(groups.values()):
        ws = sorted(ws, key=lambda w: w["bbox"][0])
        x0, y0, x1, y1 = bbox_union([w["bbox"] for w in ws])
        lines.append(
            Line(
                ws,
                x0,
                y0,
                x1,
                y1,
                size=statistics.median(w.get("size", 10.0) for w in ws),
                bold=sum(1 for w in ws if w.get("bold")) * 2 > len(ws),
                order=order,
            )
        )
    return lines


def _signature(text: str) -> str:
    return re.sub(r"\d+", "#", text.strip().lower())


def _in_margin(line: Line) -> bool:
    return line.y1 <= COORD_MAX * MARGIN_ZONE or line.y0 >= COORD_MAX * (
        1 - MARGIN_ZONE
    )


def _find_repeated_margin_signatures(pages_lines: list[list[Line]]) -> set[str]:
    """Signatures of margin lines repeated (digits masked) on many pages: running headers/footers."""
    if len(pages_lines) < REPEAT_MIN_PAGES:
        return set()
    counts: Counter[str] = Counter()
    for lines in pages_lines:
        counts.update({_signature(ln.text) for ln in lines if _in_margin(ln)})
    need = max(REPEAT_MIN_PAGES, int(0.4 * len(pages_lines)))
    return {s for s, c in counts.items() if c >= need}


def _is_furniture(line: Line, repeated: set[str]) -> bool:
    if not _in_margin(line):
        return False
    text = line.text.strip()
    return bool(PAGE_NUMBER_RE.match(text)) or _signature(text) in repeated


def _starts_item(line: Line) -> bool:
    first = line.words[0]["text"]
    if BULLET_RE.match(first):
        return True
    return bool(first[0] in "•◦▪●‣" if first else False)


def _continues(prev: Line, cur: Line) -> bool:
    """Does ``cur`` continue the paragraph whose last line is ``prev``?"""
    size = max(prev.size, 1.0)
    if abs(cur.size - prev.size) > max(0.6, 0.08 * size) or cur.bold != prev.bold:
        return False
    if _starts_item(cur):
        return False
    # same row => separate cell/column fragment
    return cur.y0 >= prev.y0 + 0.5 * prev.height


def _paragraph_gap_ok(
    prev: Line, cur: Line, page_h_pt: float, page_w_pt: float
) -> bool:
    gap_pt = (cur.y0 - prev.y1) * page_h_pt / COORD_MAX
    size_pt = prev.size
    if gap_pt > 0.9 * size_pt:
        return False
    # horizontal sanity: continuation starts at/right of the paragraph's left edge (hanging indent
    # allowed) and not far to the right (another column).
    dx_pt = (cur.x0 - prev.x0) * page_w_pt / COORD_MAX
    return -2.0 <= dx_pt <= 4 * size_pt


def _group_paragraphs(
    lines: list[Line], page_w_pt: float, page_h_pt: float
) -> list[list[Line]]:
    paragraphs: list[list[Line]] = []
    for ln in lines:
        if paragraphs:
            prev = paragraphs[-1][-1]
            if _continues(prev, ln) and _paragraph_gap_ok(
                prev, ln, page_h_pt, page_w_pt
            ):
                paragraphs[-1].append(ln)
                continue
        paragraphs.append([ln])
    return paragraphs


def _join_words(lines: list[Line]) -> list[dict[str, Any]]:
    return [w for ln in lines for w in ln.words]


# --- table detection (word geometry only; works for rule-less tables) -------------------------
TABLE_GAP_SIZES = (
    4.0  # a horizontal gap wider than this many font sizes separates cells
)
TABLE_MAX_CELL_WORDS = (
    8  # median words per cell; prose columns are longer than table cells
)
COL_TOL = 12.0  # [0,1000] units: column start alignment tolerance


@dataclass
class Row:
    words: list[dict[str, Any]]
    segments: list[list[dict[str, Any]]]
    y0: float
    y1: float


def _cluster_rows(words: list[dict[str, Any]], gap_per_size: float) -> list[Row]:
    """Visual rows (any native block) split into cell segments by wide horizontal gaps."""
    rows: list[list[dict[str, Any]]] = []
    centers: list[float] = []
    for w in sorted(words, key=lambda w: (w["bbox"][1] + w["bbox"][3]) / 2):
        cy, h = (w["bbox"][1] + w["bbox"][3]) / 2, w["bbox"][3] - w["bbox"][1]
        if rows and abs(cy - centers[-1]) < 0.5 * h:
            rows[-1].append(w)
            centers[-1] = sum(
                (x["bbox"][1] + x["bbox"][3]) / 2 for x in rows[-1]
            ) / len(rows[-1])
        else:
            rows.append([w])
            centers.append(cy)
    out: list[Row] = []
    for rw in rows:
        rw.sort(key=lambda w: w["bbox"][0])
        segs = [[rw[0]]]
        for w in rw[1:]:
            g = w["bbox"][0] - segs[-1][-1]["bbox"][2]
            if g > gap_per_size * max(w.get("size", 10.0), 1.0):
                segs.append([w])
            else:
                segs[-1].append(w)
        bb = bbox_union([w["bbox"] for w in rw])
        out.append(Row(rw, segs, bb[1], bb[3]))
    return out


def _flush_table_rows(current_rows: list[Row], tables: list[list[Row]]) -> list[Row]:
    tabular_rows = [row for row in current_rows if len(row.segments) >= 2]
    if len(tabular_rows) >= 2:
        segment_counts = [
            len(segment) for row in tabular_rows for segment in row.segments
        ]
        segment_counts.sort()
        if segment_counts[len(segment_counts) // 2] <= TABLE_MAX_CELL_WORDS:
            tables.append(current_rows)
    return []


def _detect_tables(
    words: list[dict[str, Any]], page_w_pt: float, page_h_pt: float
) -> list[list[Row]]:
    """Runs of >=2 rows with >=2 aligned cells, plus indented continuation lines of a cell."""
    if not words:
        return []
    # font size is in pt, bboxes in [0,1000] units: gap threshold = factor * size * units/pt
    rows = _cluster_rows(words, TABLE_GAP_SIZES * COORD_MAX / page_w_pt)
    tables: list[list[Row]] = []
    cur: list[Row] = []
    starts: list[float] = []

    for r in rows:
        if len(r.segments) >= 2:
            if cur and r.y0 - cur[-1].y1 > 3.0 * (cur[-1].y1 - cur[-1].y0):
                cur = _flush_table_rows(cur, tables)
                starts = []
            cur.append(r)
            starts = [s[0]["bbox"][0] for s in r.segments]
        elif cur and len(r.segments) == 1:
            x0 = r.segments[0][0]["bbox"][0]
            near = r.y0 - cur[-1].y1 <= 0.8 * (
                r.y1 - r.y0
            )  # tight leading = wrapped cell
            if near and any(abs(x0 - s) <= COL_TOL for s in starts[1:]):
                cur.append(r)
            else:
                cur = _flush_table_rows(cur, tables)
                starts = []
        else:
            cur = _flush_table_rows(cur, tables)
            starts = []
    _flush_table_rows(cur, tables)
    return tables


def _table_text(rows: list[Row]) -> str:
    """Speakable table: cells joined by commas, rows by periods; continuation lines join cells."""
    out: list[list[str]] = []
    col_x: list[float] = []
    for r in rows:
        if len(r.segments) >= 2:
            col_x = [s[0]["bbox"][0] for s in r.segments]
            out.append([" ".join(w["text"] for w in s) for s in r.segments])
        elif out:
            x0 = r.segments[0][0]["bbox"][0]
            idx = min(range(len(col_x)), key=lambda i: abs(col_x[i] - x0))
            if idx < len(out[-1]):
                out[-1][idx] += " " + " ".join(w["text"] for w in r.segments[0])
    return ". ".join(", ".join(c for c in cells if c) for cells in out)


def _flush_paragraph_run(
    drafts: list[dict[str, Any]],
    paragraph_run: list[Line],
    page: dict[str, Any],
    body_size: float,
) -> None:
    drafts.extend(_paragraph_drafts(paragraph_run, page, body_size))
    paragraph_run.clear()


def _build_page_drafts(
    page: dict[str, Any], body_size: float, repeated: set[str]
) -> list[dict[str, Any]]:
    lines = [
        ln for ln in _build_lines(page["words"]) if not _is_furniture(ln, repeated)
    ]
    kept = [w for ln in lines for w in ln.words]
    tables = _detect_tables(kept, page["width_pt"], page["height_pt"])
    table_ids: dict[int, int] = {}
    for ti, t in enumerate(tables):
        for r in t:
            for w in r.words:
                table_ids[id(w)] = ti
    # interleave: a table occupies the stream position of its first consumed line
    items: list[Any] = []
    emitted: set[int] = set()
    for ln in lines:
        free = [w for w in ln.words if id(w) not in table_ids]
        for ti in sorted({table_ids[id(w)] for w in ln.words if id(w) in table_ids}):
            if ti not in emitted:
                emitted.add(ti)
                items.append(ti)
        if free:
            if len(free) != len(ln.words):
                # line shared with a table: keep the free part as its own line
                bb = bbox_union([w["bbox"] for w in free])
                ln = Line(free, *bb, size=ln.size, bold=ln.bold, order=ln.order)
            items.append(ln)
    drafts: list[dict[str, Any]] = []
    run: list[Line] = []

    for it in items:
        if isinstance(it, Line):
            run.append(it)
            continue
        _flush_paragraph_run(drafts, run, page, body_size)
        rows = tables[it]
        spoken = _table_text(rows)
        if spoken.strip():
            drafts.append(
                {
                    "type": "table",
                    "bbox": bbox_union([w["bbox"] for r in rows for w in r.words]),
                    "text": spoken,
                    "spoken_text": spoken,
                    "words": [],
                }
            )
    _flush_paragraph_run(drafts, run, page, body_size)
    return drafts


def _paragraph_drafts(
    lines: list[Line], page: dict[str, Any], body_size: float
) -> list[dict[str, Any]]:
    drafts: list[dict[str, Any]] = []
    for para in _group_paragraphs(lines, page["width_pt"], page["height_pt"]):
        words = _join_words(para)
        if not words:
            continue
        text = " ".join(w["text"] for w in words)
        size = statistics.median(w.get("size", 10.0) for w in words)
        is_header = (
            body_size > 0
            and size >= HEADER_RATIO * body_size
            and len(words) <= HEADER_MAX_WORDS
        )
        drafts.append(
            {
                "type": "header" if is_header else "text",
                "bbox": bbox_union([w["bbox"] for w in words]),
                "text": text,
                "spoken_text": text,
                "words": [{"text": w["text"], "bbox": list(w["bbox"])} for w in words],
            }
        )
    return drafts


def build_drafts(
    anchors: dict[str, Any], body_size: float | None = None
) -> list[list[dict[str, Any]]]:
    """Per page element drafts in reading order."""
    pages = anchors["pages"]
    if body_size is None:
        sizes = [w.get("size", 10.0) for p in pages for w in p["words"]]
        body_size = statistics.median(sizes) if sizes else 0.0
    pages_lines = [_build_lines(p["words"]) for p in pages]
    repeated = _find_repeated_margin_signatures(pages_lines)
    return [_build_page_drafts(p, body_size, repeated) for p in pages]
