import difflib
import html
import re
from collections import Counter
from typing import Any

from backend.audioreader.contracts import COORD_MAX
from backend.audioreader.ingest.native import PAGE_NUMBER_RE, bbox_union

MAX_TOKEN_DIFF = 0.15
MIN_SIMILARITY = 0.85

INLINE_MATH_RE = re.compile(r"\$\$.+?\$\$|\$[^$\n]+?\$|\\\(.+?\\\)", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


_MATH_SPAN_RE = re.compile(r"\\\((.+?)\\\)|\$([^$\n]+?)\$", re.DOTALL)
_LABEL_MAX_WORDS = 4


def _replace_trivial_math_span(match: re.Match[str]) -> str:
    inner = match.group(1) if match.group(1) is not None else match.group(2)
    return inner.strip() if not re.search(r"[A-Za-z0-9\\]", inner) else match.group(0)


def _demath_trivial(text: str) -> str:
    """OCR sometimes wraps plain symbols (``~/``, ``->``) in ``\\( \\)``: unwrap spans with
    no letters or digits so they are not mistaken for formulas."""

    return _MATH_SPAN_RE.sub(_replace_trivial_math_span, text)


def strip_markdown(text: str) -> str:
    """Plain speakable text from OCR markdown (math spans are kept verbatim)."""
    text = _demath_trivial(text)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"(\*\*|__|`)", "", t)
    t = re.sub(r"(?<![\w$])[*_](\S.*?\S|\S)[*_](?![\w$])", r"\1", t)
    t = re.sub(r"^\s*[-*+]\s+", "• ", t, flags=re.MULTILINE)
    return " ".join(t.split())


def _table_to_text(raw: str) -> str:
    """Flatten an HTML/markdown table into readable text (rows separated by periods)."""
    if "<tr" in raw.lower():
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", raw, flags=re.DOTALL | re.IGNORECASE)
        out = []
        for r in rows:
            cells = re.findall(
                r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.DOTALL | re.IGNORECASE
            )
            cells = [
                " ".join(html.unescape(_TAG_RE.sub(" ", c)).split()) for c in cells
            ]
            out.append(", ".join(c for c in cells if c))
        return ". ".join(r for r in out if r)
    rows = [
        ln
        for ln in raw.splitlines()
        if ln.strip() and not re.fullmatch(r"[\s|:-]+", ln)
    ]
    cells_by_row = [
        ", ".join(c.strip() for c in ln.strip().strip("|").split("|") if c.strip())
        for ln in rows
    ]
    return ". ".join(r for r in cells_by_row if r)


def strip_formula(raw: str) -> str:
    t = raw.strip()
    for a, b in (("$$", "$$"), ("\\[", "\\]"), ("\\(", "\\)"), ("$", "$")):
        if t.startswith(a) and t.endswith(b) and len(t) >= len(a) + len(b):
            t = t[len(a) : len(t) - len(b)]
            break
    return t.strip()


def _norm_tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def similarity(a: str, b: str) -> float:
    ta, tb = _norm_tokens(a), _norm_tokens(b)
    if not ta and not tb:
        return 1.0
    return difflib.SequenceMatcher(None, ta, tb, autojunk=False).ratio()


MIN_COMPACT_SIMILARITY = 0.97


def compact_similarity(a: str, b: str) -> float:
    """Spacing/punctuation-insensitive character similarity (OCR splits ``~/.x`` or hyphens)."""
    ca, cb = (re.sub(r"\W+", "", t.lower()) for t in (a, b))
    if not ca or not cb:
        return 0.0
    return difflib.SequenceMatcher(None, ca, cb, autojunk=False).ratio()


def _center_in(bbox: list[float], block: list[float]) -> bool:
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return block[0] <= cx <= block[2] and block[1] <= cy <= block[3]


def claim_words(
    block_bbox: list[float], words: list[dict[str, Any]], used: set[int]
) -> list[tuple[int, dict[str, Any]]]:
    """Unclaimed native words centred in the block, ordered by (block, line, word)."""
    hits = [
        (i, w)
        for i, w in enumerate(words)
        if i not in used and _center_in(w["bbox"], block_bbox)
    ]
    hits.sort(key=lambda t: (t[1]["block"], t[1]["line"], t[1]["word"]))
    return hits


def align_text_block(
    ocr_text: str, block_bbox: list[float], words: list[dict[str, Any]], used: set[int]
) -> tuple[list[dict[str, Any]], str, list[float]]:
    """Return (words, spoken_text, bbox) for a text/header block; marks claimed words in ``used``."""
    plain = strip_markdown(ocr_text)
    has_math = bool(INLINE_MATH_RE.search(plain))
    hits = claim_words(block_bbox, words, used)
    if hits and not has_math:
        native_text = " ".join(w["text"] for _, w in hits)
        n_native, n_ocr = len(native_text.split()), len(plain.split())
        diff = abs(n_native - n_ocr) / max(n_native, n_ocr, 1)
        if (
            diff <= MAX_TOKEN_DIFF and similarity(native_text, plain) >= MIN_SIMILARITY
        ) or compact_similarity(native_text, plain) >= MIN_COMPACT_SIMILARITY:
            used.update(i for i, _ in hits)
            out = [{"text": w["text"], "bbox": list(w["bbox"])} for _, w in hits]
            return out, native_text, bbox_union([w["bbox"] for w in out])
    if hits and has_math:
        used.update(
            i for i, _ in hits
        )  # still consumed so they do not leak into another block
    return [], plain, list(block_bbox)


def is_label(text: str) -> bool:
    t = text.strip()
    return t.endswith(":") and len(t.split()) <= _LABEL_MAX_WORDS


def align_page(
    ocr_blocks: list[dict[str, Any]], words: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """OCR blocks (reading order) -> element drafts. Figures dropped; empty speech dropped later."""
    used: set[int] = set()
    drafts: list[dict[str, Any]] = []
    for blk in ocr_blocks:
        btype, bbox, raw = blk["type"], blk["bbox"], blk.get("text", "")
        if btype == "figure":
            continue
        if btype in ("text", "header"):
            ws, spoken, bb = align_text_block(raw, bbox, words, used)
            if btype == "header" and is_label(spoken):
                btype = "text"  # "Knowledge of:" style run-in labels are not navigable headings
            drafts.append(
                {
                    "type": btype,
                    "bbox": bb,
                    "text": strip_markdown(raw),
                    "spoken_text": spoken,
                    "words": ws,
                }
            )
        elif btype == "table":
            spoken = _table_to_text(raw)
            drafts.append(
                {
                    "type": "table",
                    "bbox": list(bbox),
                    "text": spoken,
                    "spoken_text": spoken,
                    "words": [],
                }
            )
        elif btype == "formula":
            latex = strip_formula(raw)
            drafts.append(
                {
                    "type": "formula",
                    "bbox": list(bbox),
                    "text": latex,
                    "spoken_text": latex,
                    "words": [],
                    "latex": latex,
                }
            )
    return drafts


# --- document level: running headers/footers, fallbacks -----------------------------------------
MARGIN = 0.09  # top/bottom fraction of the page where furniture lives
REPEAT_MIN_PAGES = 3
MIN_WORDS_FOR_FALLBACK = 20


def _signature(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(strip_markdown(text).lower().split()))


def _in_margin(bbox: list[float]) -> bool:
    return bbox[3] <= COORD_MAX * MARGIN or bbox[1] >= COORD_MAX * (1 - MARGIN)


def drop_furniture(
    pages_blocks: list[list[dict[str, Any]] | None],
) -> list[list[dict[str, Any]] | None]:
    """Remove page numbers and running headers/footers (repeated margin text) from OCR blocks."""
    counts: Counter[str] = Counter()
    for blocks in pages_blocks:
        counts.update(
            {
                _signature(b["text"])
                for b in blocks or []
                if b["type"] in ("text", "header") and _in_margin(b["bbox"])
            }
        )
    need = max(REPEAT_MIN_PAGES, int(0.4 * len(pages_blocks)))
    repeated = {s for s, c in counts.items() if c >= need and s}
    out: list[list[dict[str, Any]] | None] = []
    for blocks in pages_blocks:
        if blocks is None:
            out.append(None)
            continue
        keep = []
        for b in blocks:
            if b["type"] in ("text", "header") and _in_margin(b["bbox"]):
                sig = _signature(b["text"])
                if sig in repeated or PAGE_NUMBER_RE.match(sig.replace("#", "1")):
                    continue
            keep.append(b)
        out.append(keep)
    return out


def align_document(
    pages_blocks: list[list[dict[str, Any]] | None],
    anchor_pages: list[dict[str, Any]],
    fallback: list[list[dict[str, Any]]],
) -> tuple[list[list[dict[str, Any]]], list[int]]:
    """Align every page; pages whose OCR failed or came back empty use the native drafts.

    Returns (drafts per page, 0-based indices of pages that fell back to native).
    """
    cleaned = drop_furniture(pages_blocks)
    drafts: list[list[dict[str, Any]]] = []
    failed: list[int] = []
    for i, (blocks, page) in enumerate(zip(cleaned, anchor_pages, strict=True)):
        page_drafts = align_page(blocks, page["words"]) if blocks is not None else []
        if not page_drafts and (
            blocks is None or len(page["words"]) >= MIN_WORDS_FOR_FALLBACK
        ):
            if fallback[i]:
                failed.append(i)
            page_drafts = fallback[i]
        drafts.append(page_drafts)
    return drafts, failed
