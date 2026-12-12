import re
from typing import Any

from backend.audioreader.contracts import COORD_MAX
from backend.audioreader.ingest import align, native

LIGATURES = str.maketrans(
    {
        "ﬀ": "ff",
        "ﬁ": "fi",
        "ﬂ": "fl",
        "ﬃ": "ffi",
        "ﬄ": "ffl",
        "ﬅ": "st",
        "ﬆ": "st",
        "­": None,
        "\u200b": None,
    }
)
MATH_SPAN_RE = re.compile(r"\\\((.+?)\\\)|\$([^$\n]+?)\$", re.DOTALL)
SUPERSCRIPT_RE = re.compile(r"\^\{?([0-9*,\s]+)\}?")
PLAIN_MATH_RE = re.compile(r"[^\\^_$]{1,24}")
LATEX_SYMBOLS = {
    "\\in": "∈", "\\notin": "∉", "\\geq": "≥", "\\ge": "≥", "\\leq": "≤", "\\le": "≤",
    "\\neq": "≠", "\\approx": "≈", "\\times": "×", "\\cdot": "·", "\\pm": "±",
    "\\forall": "∀", "\\exists": "∃", "\\leftarrow": "←", "\\rightarrow": "→",
    "\\varepsilon": "ε", "\\epsilon": "ε", "\\eta": "η", "\\alpha": "α", "\\beta": "β",
    "\\gamma": "γ", "\\lambda": "λ", "\\mu": "μ", "\\sigma": "σ", "\\ldots": "...",
    "\\{": "{", "\\}": "}",
}  # fmt: skip
LATEX_COMMAND_RE = re.compile(r"\\[A-Za-z]+|\\[{}]")
RECOVERY_TOP = 0.14
RECOVERY_BOTTOM = 0.92
RECOVERY_MIN_WORDS = 6


def clean_native_text(text: str) -> str:
    return text.translate(LIGATURES)


def replace_symbol(match: re.Match[str]) -> str:
    return LATEX_SYMBOLS.get(match.group(0), match.group(0))


def trivial_math_text(inner: str) -> str | None:
    """Plain text of a math span that is only a superscript mark, citation or simple token."""
    inner = LATEX_COMMAND_RE.sub(replace_symbol, inner).strip()
    superscript = SUPERSCRIPT_RE.fullmatch(inner)
    if superscript:
        return superscript.group(1).strip()
    if PLAIN_MATH_RE.fullmatch(inner):
        return inner
    return None


def replace_trivial_span(match: re.Match[str]) -> str:
    inner = match.group(1) if match.group(1) is not None else match.group(2)
    plain = trivial_math_text(inner)
    return match.group(0) if plain is None else f" {plain} "


def demath_trivial(text: str) -> str:
    return MATH_SPAN_RE.sub(replace_trivial_span, text)


def plain_ocr_text(raw: str) -> str:
    return align.strip_markdown(demath_trivial(raw))


def token_core(token: str) -> str:
    return re.sub(r"^\W+|\W+$", "", token.lower())


def merge_hyphenated(
    words: list[dict[str, Any]], reference_cores: set[str]
) -> list[dict[str, Any]]:
    """Join ``opti-`` + ``mization`` across a line break when the OCR text confirms the form.

    The merged token keeps the box of its first fragment (one box per spoken token).
    """
    merged: list[dict[str, Any]] = []
    index = 0
    while index < len(words):
        word = words[index]
        text = clean_native_text(word["text"])
        following = words[index + 1] if index + 1 < len(words) else None
        joined = joined_hyphenation(text, word, following, reference_cores)
        if joined is not None and following is not None:
            merged.append({"text": joined, "bbox": list(word["bbox"])})
            index += 2
            continue
        merged.append({"text": text, "bbox": list(word["bbox"])})
        index += 1
    return merged


def joined_hyphenation(
    text: str,
    word: dict[str, Any],
    following: dict[str, Any] | None,
    reference_cores: set[str],
) -> str | None:
    if following is None or len(text) < 3 or not text.endswith("-"):
        return None
    next_text = clean_native_text(following["text"])
    same_line = (word["block"], word["line"]) == (following["block"], following["line"])
    if same_line or not next_text[:1].islower():
        return None
    for candidate in (text[:-1] + next_text, text + next_text):
        if token_core(candidate) in reference_cores:
            return candidate
    return None


def reference_cores(plain: str) -> set[str]:
    return {token_core(token) for token in plain.split()}


def accepts_native(native_text: str, plain: str) -> bool:
    native_count, plain_count = len(native_text.split()), len(plain.split())
    difference = abs(native_count - plain_count) / max(native_count, plain_count, 1)
    if (
        difference <= align.MAX_TOKEN_DIFF
        and align.similarity(native_text, plain) >= align.MIN_SIMILARITY
    ):
        return True
    return align.compact_similarity(native_text, plain) >= align.MIN_COMPACT_SIMILARITY


def merge_text_block(
    block: dict[str, Any], words: list[dict[str, Any]], used: set[int]
) -> dict[str, Any]:
    """Native words and text when they confirm the OCR text; OCR text otherwise."""
    raw = block.get("text", "")
    plain = plain_ocr_text(raw)
    ocr_text = align.strip_markdown(raw)
    hits = align.claim_words(block["bbox"], words, used)
    used.update(index for index, _ in hits)
    element_type = block["type"]
    if element_type == "header" and align.is_label(plain):
        element_type = "text"
    draft = {
        "type": element_type,
        "bbox": list(block["bbox"]),
        "text": ocr_text,
        "spoken_text": ocr_text,
        "words": [],
    }
    if not hits or align.INLINE_MATH_RE.search(plain):
        return draft
    merged = merge_hyphenated([word for _, word in hits], reference_cores(plain))
    native_text = " ".join(word["text"] for word in merged)
    if not accepts_native(native_text, plain):
        return draft
    draft["spoken_text"] = native_text
    draft["words"] = merged
    draft["bbox"] = native.bbox_union([word["bbox"] for word in merged])
    return draft


def claim_box(box: list[float], words: list[dict[str, Any]], used: set[int]) -> None:
    used.update(index for index, _ in align.claim_words(box, words, used))


def merge_block(
    block: dict[str, Any], words: list[dict[str, Any]], used: set[int]
) -> list[dict[str, Any]]:
    if block["type"] in ("text", "header"):
        return [merge_text_block(block, words, used)]
    claim_box(block["bbox"], words, used)
    return align.align_page([block], [])


def in_recovery_zone(word: dict[str, Any]) -> bool:
    center = (word["bbox"][1] + word["bbox"][3]) / 2
    return COORD_MAX * RECOVERY_TOP <= center <= COORD_MAX * RECOVERY_BOTTOM


def recover_unclaimed(page: dict[str, Any], used: set[int]) -> list[dict[str, Any]]:
    """Paragraphs of native text the OCR did not cover (outside page margins)."""
    leftover = [
        word
        for index, word in enumerate(page["words"])
        if index not in used and in_recovery_zone(word)
    ]
    lines = native._build_lines(leftover)
    drafts = native._paragraph_drafts(lines, page, 0.0)
    return [d for d in drafts if len(d["words"]) >= RECOVERY_MIN_WORDS]


def insert_by_position(
    drafts: list[dict[str, Any]], extra: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    result = list(drafts)
    for draft in extra:
        top = draft["bbox"][1]
        position = next(
            (i for i, other in enumerate(result) if other["bbox"][1] > top),
            len(result),
        )
        result.insert(position, draft)
    return result


def merge_page(
    blocks: list[dict[str, Any]], page: dict[str, Any]
) -> tuple[list[dict[str, Any]], int]:
    """Element drafts of one page and the number of recovered native paragraphs."""
    used: set[int] = set()
    drafts: list[dict[str, Any]] = []
    for block in blocks:
        drafts.extend(merge_block(block, page["words"], used))
    recovered = recover_unclaimed(page, used)
    return insert_by_position(drafts, recovered), len(recovered)


def merge_document(
    pages_blocks: list[list[dict[str, Any]] | None],
    anchor_pages: list[dict[str, Any]],
    fallback: list[list[dict[str, Any]]],
) -> tuple[list[list[dict[str, Any]]], dict[str, Any]]:
    """OCR structure plus native text; pages without usable OCR keep the native drafts."""
    cleaned = align.drop_furniture(pages_blocks)
    drafts: list[list[dict[str, Any]]] = []
    native_pages: list[int] = []
    recovered_total = 0
    for index, (blocks, page) in enumerate(zip(cleaned, anchor_pages, strict=True)):
        page_drafts, recovered = merge_page(blocks, page) if blocks else ([], 0)
        recovered_total += recovered
        if not page_drafts and fallback[index]:
            native_pages.append(index)
            page_drafts = fallback[index]
        drafts.append(page_drafts)
    return drafts, document_stats(drafts, native_pages, recovered_total)


def document_stats(
    drafts: list[list[dict[str, Any]]], native_pages: list[int], recovered: int
) -> dict[str, Any]:
    elements = [draft for page in drafts for draft in page]
    return {
        "elements": len(elements),
        "with_words": sum(1 for draft in elements if draft["words"]),
        "native_pages": native_pages,
        "recovered_paragraphs": recovered,
    }
