import re
from collections import Counter
from typing import Any

MARGIN_FRACTION = 0.2
MINIMUM_REPEAT_PAGES = 3
MAXIMUM_FURNITURE_WORDS = 15
SPEAKABLE_TYPES = ("text", "header")
REFERENCE_HEADINGS = frozenset(["bibliography", "works cited", "literature cited"])
REFERENCE_PREFIXES = ("references", "patent documents cited")
REFERENCE_END_PREFIXES = ("appendix", "supplementary")
JOINING_STOP_WORDS = frozenset(
    ["and", "or", "to", "of", "the", "a", "an", "nor", "for", "in", "on", "as"]
)
ROMAN_NUMERAL_RE = re.compile(r"[IVX]+[.,;:)]*")
PAGE_NUMBER_RE = re.compile(r"\d{1,4}")
EQUATION_NUMBER_RE = re.compile(r"\((\d{1,3})\)")
ALGORITHM_START_RE = re.compile(r"Algorithm\s+\d+\b")
ALGORITHM_LINE_NUMBER_RE = re.compile(r"\d{1,3}:,?")
ORCID_RE = re.compile(r"\d?\[\d{4}(?:[-\u2212\u2013]\d{3}[\dX]){2,3}\]")
CAPTION_RE = re.compile(
    r"(?P<kind>Fig(?:ure)?|Table|Tab)\.?\s*[A-Z]?\d+[a-z]?\s*[.:|\u2013-]"
)
FRAGMENT_MAXIMUM_WORDS = 4
SUM_MARKER = "X"
MATH_NEIGHBOUR_CHARACTERS = "∈≤≥∀"


def _draft_tokens(draft: dict[str, Any]) -> list[dict[str, Any]]:
    words = draft.get("words") or []
    if words and [word["text"] for word in words] == draft["spoken_text"].split():
        return [dict(word) for word in words]
    return [{"text": text, "bbox": None} for text in draft["spoken_text"].split()]


def _store_tokens(draft: dict[str, Any], tokens: list[dict[str, Any]]) -> None:
    draft.setdefault("text", draft["spoken_text"])
    had_boxes = bool(draft.get("words"))
    draft["spoken_text"] = " ".join(token["text"] for token in tokens)
    draft["words"] = (
        [token for token in tokens if token["bbox"] is not None] if had_boxes else []
    )
    if had_boxes and len(draft["words"]) != len(tokens):
        draft["words"] = []


def _signature(draft: dict[str, Any]) -> str:
    """Headings repeat verbatim; page-number-bearing text ('Page 3') matches with digits masked.

    Why: 'Chapter 1 Heading' and 'Chapter 2 Heading' are real section titles, not furniture.
    """
    text = " ".join(draft["spoken_text"].lower().split())
    return text if draft["type"] == "header" else re.sub(r"\d+", "#", text)


def _in_margin(bbox: list[float]) -> bool:
    return bbox[3] <= 1000 * MARGIN_FRACTION or bbox[1] >= 1000 * (1 - MARGIN_FRACTION)


def _is_margin_text(draft: dict[str, Any]) -> bool:
    return (
        draft["type"] in SPEAKABLE_TYPES
        and _in_margin(draft["bbox"])
        and len(draft["spoken_text"].split()) <= MAXIMUM_FURNITURE_WORDS
    )


def _remove_page_furniture(drafts: list[list[dict[str, Any]]]) -> int:
    """Drop page numbers and running headers: margin text repeated on several pages.

    Why: a reader hears "A. Semenov and others" and a bare page number on every page turn.
    """
    counts: Counter[str] = Counter()
    for page_drafts in drafts:
        counts.update(
            {_signature(draft) for draft in page_drafts if _is_margin_text(draft)}
        )
    minimum_pages = max(MINIMUM_REPEAT_PAGES, int(0.4 * len(drafts)))
    repeated = {
        signature for signature, count in counts.items() if count >= minimum_pages
    }
    removed = 0
    for page_drafts in drafts:
        kept = [draft for draft in page_drafts if not _is_furniture(draft, repeated)]
        removed += len(page_drafts) - len(kept)
        page_drafts[:] = kept
    return removed


def _is_furniture(draft: dict[str, Any], repeated: set[str]) -> bool:
    if not _is_margin_text(draft):
        return False
    text = draft["spoken_text"].strip()
    return _signature(draft) in repeated or (
        draft["type"] == "text" and bool(PAGE_NUMBER_RE.fullmatch(text))
    )


def _caption_kind(draft: dict[str, Any]) -> str | None:
    if draft["type"] not in SPEAKABLE_TYPES:
        return None
    match = CAPTION_RE.match(draft["spoken_text"].lstrip())
    if match is None:
        return None
    return "table" if match.group("kind").startswith("Tab") else "figure"


def _mostly_non_alphabetic(text: str) -> bool:
    words = text.split()
    alphabetic = sum(1 for word in words if any(c.isalpha() for c in word))
    return len(words) > 0 and alphabetic / len(words) < 0.5


def _is_graphic_fragment(draft: dict[str, Any]) -> bool:
    """Cells, axis labels and legend entries: tiny or numeric elements tied to the graphic."""
    if draft["type"] == "table":
        return True
    if draft["type"] not in SPEAKABLE_TYPES or draft["type"] == "header":
        return False
    text = draft["spoken_text"]
    return len(text.split()) <= FRAGMENT_MAXIMUM_WORDS or _mostly_non_alphabetic(text)


def _graphic_indexes(page_drafts: list[dict[str, Any]]) -> set[int]:
    """Indexes of tables, captions and the fragment runs that belong to them.

    Why: a table read cell by cell or a figure's axis labels are noise when listened to. Table
    captions sit above their cells and figure captions below their graphic, so the fragment run
    is collected after the former and before the latter.
    """
    indexes = {
        index for index, draft in enumerate(page_drafts) if draft["type"] == "table"
    }
    for index, draft in enumerate(page_drafts):
        kind = _caption_kind(draft)
        if kind is None:
            continue
        indexes.add(index)
        step = 1 if kind == "table" else -1
        neighbour = index + step
        while 0 <= neighbour < len(page_drafts) and _is_graphic_fragment(
            page_drafts[neighbour]
        ):
            indexes.add(neighbour)
            neighbour += step
    return indexes


def drop_tables_and_figures(drafts: list[list[dict[str, Any]]]) -> int:
    """Remove tables, figures' text, and their captions from the spoken document."""
    removed = 0
    for page_drafts in drafts:
        indexes = _graphic_indexes(page_drafts)
        removed += len(indexes)
        page_drafts[:] = [
            draft for index, draft in enumerate(page_drafts) if index not in indexes
        ]
    return removed


def _heading_key(draft: dict[str, Any]) -> str:
    text = draft["spoken_text"].lower().strip(" .:")
    return re.sub(r"^\d+(?:\.\d+)*\s+", "", text)


def _reference_event(draft: dict[str, Any]) -> bool | None:
    """True where a bibliography starts, False where it ends, None for any other draft."""
    key = _heading_key(draft)
    if draft["type"] not in SPEAKABLE_TYPES or len(key) >= 40:
        return None
    if key in REFERENCE_HEADINGS or key.startswith(REFERENCE_PREFIXES):
        return True
    if key.startswith(REFERENCE_END_PREFIXES):
        return False
    return None


def references_open_at_end(page_drafts: list[dict[str, Any]]) -> bool | None:
    """Whether the bibliography is open after this page, or None if the page says nothing."""
    state = None
    for draft in page_drafts:
        event = _reference_event(draft)
        if event is not None:
            state = event
    return state


def _drop_reference_sections(
    drafts: list[list[dict[str, Any]]], inside: bool = False
) -> int:
    """Remove the bibliography: reading entries like 'Journal of X 34(3), 705-726' is noise.

    ``inside`` says the bibliography is already open on the first page (a later chunk).
    """
    removed = 0
    for page_drafts in drafts:
        kept = []
        for draft in page_drafts:
            event = _reference_event(draft)
            if event is True or (event is False and inside):
                inside = event
            if inside:
                removed += 1
            else:
                kept.append(draft)
        page_drafts[:] = kept
    return removed


def _union_on_line(first: list[float], second: list[float]) -> list[float]:
    same_line = abs(first[1] - second[1]) < (first[3] - first[1]) * 0.5
    if not same_line:
        return list(first)
    return [first[0], min(first[1], second[1]), second[2], max(first[3], second[3])]


def _joined_text(stem: str, continuation: str) -> str:
    if stem.endswith("\u00ad"):
        return stem[:-1] + continuation
    keeps_hyphen = stem[:-1].isupper() and (
        continuation.isupper() or bool(ROMAN_NUMERAL_RE.fullmatch(continuation))
    )
    return stem + continuation if keeps_hyphen else stem[:-1] + continuation


def _continues_hyphenation(stem: str, continuation: str) -> bool:
    if stem.endswith("\u00ad"):
        return len(stem) > 2 and continuation[:1].isalpha()
    if len(stem) < 3 or not stem.endswith("-") or not stem[-2].isalpha():
        return False
    if not continuation[:1].isalpha() or continuation.lower() in JOINING_STOP_WORDS:
        return False
    return continuation[0].islower() or stem[:-1].isupper()


def _join_hyphenated_words(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """'emer- gency' -> 'emergency': undo line-break hyphenation; the highlight keeps the first box."""
    joined: list[dict[str, Any]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        following = tokens[index + 1] if index + 1 < len(tokens) else None
        if following and _continues_hyphenation(token["text"], following["text"]):
            box = token["bbox"]
            if box is not None and following["bbox"] is not None:
                box = _union_on_line(box, following["bbox"])
            joined.append(
                {"text": _joined_text(token["text"], following["text"]), "bbox": box}
            )
            index += 2
        else:
            joined.append(token)
            index += 1
    return joined


def _strip_orcid_markers(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """'Semenov1[0009-...-1244]' -> 'Semenov': the ORCID and its affiliation digit are not speech."""
    cleaned = []
    for token in tokens:
        text = ORCID_RE.sub("", token["text"])
        if text:
            cleaned.append({**token, "text": text})
    return cleaned


def _strip_algorithm_line_numbers(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """'1: for each ...' -> 'for each ...': pseudocode line labels are layout, not content."""
    return [
        token
        for token in tokens
        if not ALGORITHM_LINE_NUMBER_RE.fullmatch(token["text"])
    ]


def _page_has_algorithm(page_drafts: list[dict[str, Any]]) -> bool:
    return any(ALGORITHM_START_RE.match(draft["spoken_text"]) for draft in page_drafts)


def _label_equation_number(draft: dict[str, Any]) -> None:
    match = EQUATION_NUMBER_RE.fullmatch(draft["spoken_text"].strip())
    if match and len(draft["spoken_text"].split()) == 1:
        tokens = _draft_tokens(draft)
        tokens[0]["text"] = f"equation {match.group(1)}"
        draft.setdefault("text", draft["spoken_text"])
        draft["spoken_text"] = tokens[0]["text"]
        draft["words"] = []


def _neighbour_is_math(page_drafts: list[dict[str, Any]], index: int) -> bool:
    neighbours = page_drafts[max(0, index - 1) : index + 2]
    return any(
        character in draft["spoken_text"]
        for draft in neighbours
        for character in MATH_NEIGHBOUR_CHARACTERS
    )


def _label_sum_markers(page_drafts: list[dict[str, Any]]) -> None:
    """Fonts often extract the summation sign as a lone 'X'; speak it as 'sum' inside math."""
    for index, draft in enumerate(page_drafts):
        if draft["spoken_text"].strip() == SUM_MARKER and _neighbour_is_math(
            page_drafts, index
        ):
            draft.setdefault("text", draft["spoken_text"])
            draft["spoken_text"] = "sum"
            draft["words"] = []


def _clean_draft(draft: dict[str, Any], in_algorithm: bool) -> None:
    if draft["type"] not in SPEAKABLE_TYPES + ("table",):
        return
    tokens = _draft_tokens(draft)
    cleaned = _join_hyphenated_words(_strip_orcid_markers(tokens))
    if in_algorithm:
        cleaned = _strip_algorithm_line_numbers(cleaned)
    if [token["text"] for token in cleaned] != [token["text"] for token in tokens]:
        _store_tokens(draft, cleaned)


def clean_drafts(
    drafts: list[list[dict[str, Any]]],
    skip_references: bool = True,
    skip_graphics: bool = True,
    in_references: bool = False,
) -> dict[str, int]:
    """Structure-level cleanup that must run before speech normalization; returns counters."""
    counters = {"furniture_removed": _remove_page_furniture(drafts)}
    counters["graphic_elements_removed"] = (
        drop_tables_and_figures(drafts) if skip_graphics else 0
    )
    counters["reference_elements_removed"] = (
        _drop_reference_sections(drafts, in_references) if skip_references else 0
    )
    for page_drafts in drafts:
        in_algorithm = _page_has_algorithm(page_drafts)
        for draft in page_drafts:
            _label_equation_number(draft)
            _clean_draft(draft, in_algorithm)
        _label_sum_markers(page_drafts)
    return counters
