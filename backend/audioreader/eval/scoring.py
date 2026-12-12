import re
from dataclasses import dataclass

_MARKUP_CHARACTERS = frozenset("\\^_{}$")
_COMMENTARY_RE = re.compile(
    r"\b(here is|here's|this (?:is|means|equation|formula|expression)|note that|"
    r"the formula|the expression|spoken form|as follows|in other words|i will)\b"
    r"|^(?:sure|okay|certainly)\b",
    re.IGNORECASE,
)
_PUNCTUATION_RE = re.compile(r"[^\w\s]|_", re.UNICODE)
_LENGTH_RATIO_LIMITS = (0.25, 4.0)


@dataclass(frozen=True)
class TextScore:
    exact_match: bool
    normalized_match: bool
    key_token_recall: float
    has_markup: bool
    has_digits: bool
    has_commentary: bool
    length_ratio: float
    is_length_sane: bool
    rule_score: float


def normalize_for_match(text: str) -> str:
    """Lowercase, drop punctuation (hyphens become spaces) and collapse whitespace."""
    spaced = text.lower().replace("-", " ")
    return " ".join(_PUNCTUATION_RE.sub("", spaced).split())


def key_token_recall(expected: str, got: str) -> float:
    expected_tokens = normalize_for_match(expected).split()
    if not expected_tokens:
        return 1.0
    got_tokens = set(normalize_for_match(got).split())
    present_count = sum(1 for token in expected_tokens if token in got_tokens)
    return present_count / len(expected_tokens)


def has_markup(text: str) -> bool:
    return any(character in _MARKUP_CHARACTERS for character in text)


def has_digits(text: str) -> bool:
    return any(character.isdigit() for character in text)


def has_commentary(text: str) -> bool:
    return bool(_COMMENTARY_RE.search(text))


def length_ratio(expected: str, got: str) -> float:
    expected_words = len(expected.split())
    got_words = len(got.split())
    if expected_words == 0:
        return 1.0 if got_words == 0 else float(got_words)
    return got_words / expected_words


def is_length_sane(expected: str, got: str) -> bool:
    ratio = length_ratio(expected, got)
    if not expected.strip():
        return not got.strip()
    low, high = _LENGTH_RATIO_LIMITS
    return low <= ratio <= high


def combine_rule_score(recall: float, clean_flags: tuple[bool, bool, bool]) -> float:
    """Recall scaled by the fraction of clean checks (no markup, no digits, no commentary)."""
    passed_count = sum(1 for is_clean in clean_flags if is_clean)
    return recall * passed_count / len(clean_flags)


def score_text(expected: str, got: str) -> TextScore:
    recall = key_token_recall(expected, got)
    markup = has_markup(got)
    digits = has_digits(got)
    commentary = has_commentary(got)
    return TextScore(
        exact_match=expected.strip() == got.strip(),
        normalized_match=normalize_for_match(expected) == normalize_for_match(got),
        key_token_recall=recall,
        has_markup=markup,
        has_digits=digits,
        has_commentary=commentary,
        length_ratio=length_ratio(expected, got),
        is_length_sane=is_length_sane(expected, got),
        rule_score=combine_rule_score(recall, (not markup, not digits, not commentary)),
    )
