import re

from backend.audioreader.ingest import spoken_numbers as numbers
from backend.audioreader.ingest.config_data import load_table

_CHEMISTRY = load_table("chemistry")
KNOWN_CHEMICAL_NAMES: dict[str, str] = _CHEMISTRY["compounds"]
_FORMULA_PATTERN = re.compile(
    "|".join(
        sorted(
            (re.escape(formula) for formula in KNOWN_CHEMICAL_NAMES),
            key=len,
            reverse=True,
        )
    )
)

ELEMENT_NAMES: dict[str, str] = _CHEMISTRY["elements"]
POLYATOMIC_ION_NAMES: dict[str, str] = _CHEMISTRY["polyatomic_ions"]
_ELEMENT_SYMBOLS = "|".join(sorted(ELEMENT_NAMES, key=len, reverse=True))
_ELEMENT_COUNT_RE = re.compile(rf"({_ELEMENT_SYMBOLS})(\d*)")
_ELEMENT_SEQUENCE_RE = re.compile(rf"(?:(?:{_ELEMENT_SYMBOLS})\d*)+")
_ION_RE = re.compile(
    rf"({_ELEMENT_SYMBOLS}|{'|'.join(sorted(POLYATOMIC_ION_NAMES, key=len, reverse=True))})(\d?)([+-])"
)
_COMPOSITION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)?(.+)")
_COMPOSITION_SEPARATOR_RE = re.compile(r"(?<=[A-Za-z0-9)])[-\u2013\u2212](?=\d|[A-Z])")
_MINIMUM_ELEMENT_SEQUENCE_LENGTH = 4
_MAXIMUM_ATOM_COUNT_DIGITS = 2
_OXIDE_RE = re.compile(r"([A-Z][a-z]?)(\d*)O(\d*)")
_OXIDE_PREFIXES: dict[str, str] = _CHEMISTRY["oxide_prefixes"]
_NOT_CHEMICAL = frozenset(_CHEMISTRY["not_chemical"])
_NOBLE_GASES = frozenset(_CHEMISTRY["noble_gases"])
_BARE_ANION_SYMBOLS = frozenset(_CHEMISTRY["bare_anion_symbols"])
_TWO_LETTER_SYMBOL_RE = re.compile(r"[A-Z][a-z]")
_MINUS_VARIANTS = str.maketrans({"\u2212": "-", "\u2013": "-"})
_COEFFICIENT_RE = re.compile(r"(\d+)(.+)")
_ELECTRON_RE = re.compile(r"(\d*)e-")
_LATEX_ION_MARKUP_RE = re.compile(r"[_^{}]")
_LEADING_EDGE_RE = re.compile(r"^[(\[{<'\"]+")
_TRAILING_EDGE_RE = re.compile(r"[)\]}>'\".,;:!?]+$")
ARROW_TOKENS = frozenset({"\u2192", "->", "\u27f6"})


def find_known_chemical_formulas(text: str) -> list[tuple[str, str]]:
    """Return known chemical formulas and their spoken names in source order."""
    return [
        (match.group(), KNOWN_CHEMICAL_NAMES[match.group()])
        for match in _FORMULA_PATTERN.finditer(text)
    ]


def _speak_ion(token: str) -> str | None:
    """'V4+' -> 'vanadium four plus'; polyatomic ions are named without charge words."""
    match = _ION_RE.fullmatch(token)
    if match is None:
        return None
    symbol, digits, sign = match.groups()
    if symbol in POLYATOMIC_ION_NAMES:
        return POLYATOMIC_ION_NAMES[symbol]
    if len(symbol) == 1 and not digits:
        return None  # 'I-' or 'C+' are far more often prose than ions
    if symbol in _NOBLE_GASES or (
        sign == "-" and not digits and symbol not in _BARE_ANION_SYMBOLS
    ):
        return None  # 'Ar-' is a line-break hyphen after a word, not an anion
    charge = numbers.number_text_words(digits) + " " if digits else ""
    return f"{ELEMENT_NAMES[symbol]} {charge}{'plus' if sign == '+' else 'minus'}"


def _speak_oxide(token: str) -> str | None:
    """'TiO2' -> 'titanium dioxide', 'La2O3' -> 'lanthanum trioxide' (any element + oxygen)."""
    match = _OXIDE_RE.fullmatch(token)
    if match is None:
        return None
    symbol, _, oxygen_count = match.groups()
    if (
        symbol == "O"
        or symbol not in ELEMENT_NAMES
        or oxygen_count not in _OXIDE_PREFIXES
    ):
        return None
    return f"{ELEMENT_NAMES[symbol]} {_OXIDE_PREFIXES[oxygen_count]}oxide"


def _speak_element_sequence(token: str) -> str | None:
    """'Fe3Ni3CoCrAl' -> 'iron three, nickel three, cobalt, chromium, aluminum'."""
    if len(token) < _MINIMUM_ELEMENT_SEQUENCE_LENGTH:
        return None
    if _ELEMENT_SEQUENCE_RE.fullmatch(token) is None:
        return None
    if _TWO_LETTER_SYMBOL_RE.search(token) is None:
        return None  # 'BPV9' or 'SCNB' are sample codes, not alloys
    pairs = _ELEMENT_COUNT_RE.findall(token)
    if len(pairs) < 2 or (len(pairs) == 2 and not any(count for _, count in pairs)):
        return None
    if any(len(count) > _MAXIMUM_ATOM_COUNT_DIGITS for _, count in pairs):
        return None
    return ", ".join(
        " ".join(
            [ELEMENT_NAMES[symbol]]
            + ([numbers.number_text_words(count)] if count else [])
        )
        for symbol, count in pairs
    )


def _speak_composition_part(part: str) -> str | None:
    match = _COMPOSITION_PART_RE.fullmatch(part)
    if match is None or match.group(2) not in KNOWN_CHEMICAL_NAMES:
        return None
    amount, formula = match.groups()
    name = KNOWN_CHEMICAL_NAMES[formula]
    return f"{numbers.number_text_words(amount)} {name}" if amount else name


def _speak_composition(token: str) -> str | None:
    """'40P2O5-25B2O3-35BaO' -> names with amounts; the dashes become pauses."""
    parts = _COMPOSITION_SEPARATOR_RE.split(token)
    if len(parts) < 2:
        return None
    spoken_parts = [_speak_composition_part(part) for part in parts]
    if any(spoken is None for spoken in spoken_parts):
        return None
    return ", ".join(spoken_parts)


def _speak_electron(token: str) -> str | None:
    match = _ELECTRON_RE.fullmatch(token)
    if match is None:
        return None
    count = match.group(1)
    if not count:
        return "an electron"
    return f"{numbers.number_text_words(count)} {'electron' if count == '1' else 'electrons'}"


def _speak_with_coefficient(token: str) -> str | None:
    """'2H2O' -> 'two water': a reaction coefficient in front of a known species."""
    match = _COEFFICIENT_RE.fullmatch(token)
    if match is None:
        return None
    coefficient, species = match.groups()
    spoken = speak_chemical_token(species)
    if spoken is None or species.isdigit():
        return None
    return f"{numbers.number_text_words(coefficient)} {spoken}"


def _speak_ratio(token: str) -> str | None:
    """'V4+/V5+' -> 'vanadium four plus over vanadium five plus'."""
    parts = token.split("/")
    if len(parts) != 2:
        return None
    spoken = [speak_chemical_token(part) for part in parts]
    return None if None in spoken else " over ".join(spoken)


def _speak_hyphenated_modifier(token: str) -> str | None:
    """'V2O5-doped' -> 'vanadium pentoxide doped'."""
    formula, separator, modifier = token.partition("-")
    if not separator or not modifier.isalpha() or not modifier.islower():
        return None
    spoken = KNOWN_CHEMICAL_NAMES.get(formula)
    return None if spoken is None else f"{spoken} {modifier}"


def speak_chemical_token(token: str) -> str | None:
    """Deterministic spoken form of one chemical token, or None when it is not chemistry."""
    token = token.translate(_MINUS_VARIANTS)
    if token in _NOT_CHEMICAL:
        return None
    if token in KNOWN_CHEMICAL_NAMES:
        return KNOWN_CHEMICAL_NAMES[token]
    for speaker in (
        _speak_ion,
        _speak_oxide,
        _speak_composition,
        _speak_element_sequence,
        _speak_electron,
        _speak_ratio,
        _speak_hyphenated_modifier,
    ):
        spoken = speaker(token)
        if spoken is not None:
            return spoken
    return _speak_with_coefficient(token)


def _speak_chemical_word(word: str) -> str | None:
    """Whole word first (parentheses belong to formulas), then without punctuation edges."""
    if _LATEX_ION_MARKUP_RE.search(word):
        word = _LATEX_ION_MARKUP_RE.sub("", word)
    spoken = speak_chemical_token(word)
    if spoken is not None:
        return spoken
    lead = _LEADING_EDGE_RE.match(word)
    lead_text = lead.group() if lead else ""
    trail = _TRAILING_EDGE_RE.search(word[len(lead_text) :])
    trail_text = trail.group() if trail else ""
    core = word[len(lead_text) : len(word) - len(trail_text)]
    spoken = speak_chemical_token(core) if core else None
    return None if spoken is None else f"{lead_text}{spoken}{trail_text}"


def _name_bare_elements(
    words: list[str], spoken_words: list[str], arrow_index: int
) -> None:
    for neighbour in (arrow_index - 1, arrow_index + 1):
        element = _speak_reaction_species(words, neighbour)
        if element is not None:
            spoken_words[neighbour] = element


def _is_chemical_word(words: list[str], index: int) -> bool:
    return 0 <= index < len(words) and _speak_chemical_word(words[index]) is not None


def _speak_reaction_species(words: list[str], index: int) -> str | None:
    """A bare element symbol beside a reaction arrow is the element itself: '-> Cu' -> 'copper'."""
    if not 0 <= index < len(words):
        return None
    return ELEMENT_NAMES.get(words[index].strip(".,;:"))


def speak_chemical_words(words: list[str]) -> list[str]:
    """Replace chemical words by their spoken names; reaction arrows between species become 'yields'."""
    spoken_words = list(words)
    for index, word in enumerate(words):
        if word in ARROW_TOKENS:
            if _is_chemical_word(words, index - 1) or _is_chemical_word(
                words, index + 1
            ):
                spoken_words[index] = "yields"
                _name_bare_elements(words, spoken_words, index)
            continue
        spoken = _speak_chemical_word(word)
        if spoken is not None:
            spoken_words[index] = spoken
    return spoken_words
