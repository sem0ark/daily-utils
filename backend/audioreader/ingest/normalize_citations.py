import re

CITATION_RE = re.compile(r"\[(\d+(?:\s?[,–−-]\s?\d+)*)\]([,.;:)]*)")
RUN_JOINERS = frozenset(["and", "or", ","])
SENTENCE_PUNCTUATION = ",.;:!?"
# Words after which the citation is the object of the sentence ("see [3]", "in [2]"), so
# dropping it would leave a hole; after a name or noun ("Church et al. [12]") it is dropped.
SPOKEN_AFTER = frozenset(
    [
        "in",
        "see",
        "to",
        "and",
        "or",
        "of",
        "by",
        "from",
        "with",
        "also",
        "cf",
        "papers",
        "paper",
        "works",
        "studies",
        "references",
        "reference",
        "refs",
        "ref",
        "at",
        "on",
        "as",
    ]
)


def _previous_word(words: list[str], index: int) -> str:
    if index == 0:
        return ""
    return re.sub(r"[^\w]", "", words[index - 1]).lower()


def _run_end(words: list[str], start: int) -> int:
    """Index after the citations (and joiners between them) that begin at ``start``."""
    end = start + 1
    while end < len(words):
        if CITATION_RE.fullmatch(words[end]):
            end += 1
        elif (
            words[end].lower().strip(",") in RUN_JOINERS
            and end + 1 < len(words)
            and CITATION_RE.fullmatch(words[end + 1])
        ):
            end += 2
        else:
            break
    return end


def _spoken_numbers(match: re.Match[str]) -> str:
    numbers = re.sub(r"\s?[–−-]\s?", " to ", match.group(1))
    return numbers.replace(",", ", ")


def _speak_run(words: list[str], start: int, end: int) -> None:
    first = True
    for index in range(start, end):
        match = CITATION_RE.fullmatch(words[index])
        if match is None:
            continue
        label = (
            "reference" if first and end - start == 1 else "references" if first else ""
        )
        spoken = f"{label} {_spoken_numbers(match)}{match.group(2)}".strip()
        words[index] = spoken
        first = False


def _attach_punctuation(words: list[str], start: int, trailing: str) -> None:
    """Keep the sentence break a dropped citation carried: 'results [12].' -> 'results.'"""
    punctuation = "".join(
        character for character in trailing if character in SENTENCE_PUNCTUATION
    )
    if not punctuation:
        return
    for index in range(start - 1, -1, -1):
        if words[index]:
            if words[index][-1] not in SENTENCE_PUNCTUATION:
                words[index] += punctuation[-1]
            return


def _drop_run(words: list[str], start: int, end: int) -> None:
    trailing = ""
    for index in range(start, end):
        match = CITATION_RE.fullmatch(words[index])
        if match is not None:
            trailing = match.group(2)
        words[index] = ""
    _attach_punctuation(words, start, trailing)


def rewrite_citations(raw_words: list[str]) -> list[str]:
    """Speak or drop numeric citations, one decision per run of adjacent citations."""
    words = list(raw_words)
    index = 0
    while index < len(words):
        if not CITATION_RE.fullmatch(words[index]):
            index += 1
            continue
        end = _run_end(words, index)
        if _previous_word(words, index) in SPOKEN_AFTER:
            _speak_run(words, index, end)
        else:
            _drop_run(words, index, end)
        index = end
    return words
