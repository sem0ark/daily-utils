import itertools
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from backend.audioreader.ingest import chemistry
from backend.audioreader.ingest import normalize_rules as rules
from backend.audioreader.ingest import spoken_numbers as numbers
from backend.audioreader.ingest.normalize_citations import rewrite_citations

SPEAKABLE_ELEMENT_TYPES = ("text", "header", "table")

_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_LEAD_RE = re.compile(r"^[(\[{<']+")
_TRAIL_RE = re.compile(r"[)\]}>'.,;:!?…]+$")
_NUMBER_RE = re.compile(_NUMBER)
_MICRO_UNIT_RE = re.compile(r"[µμ]([mgsLlAFVW])(?![A-Za-z])")
_RING_DEGREE_RE = re.compile(r"[◦∘˚º]([CFK])(?![A-Za-z])")
_INVERSE_UNIT_RE = re.compile(r"([A-Za-z]{1,3})-(\d)")
_CARDINALITY_RE = re.compile(r"\|([A-Za-z]\w*)\|")
_SET_BAR_RE = re.compile(r"(?<=\w)\|(?=\w)")
_ELLIPSIS_DOTS = frozenset([".", "·", "⋅", "…", "∙"])
_CITATION_RE = re.compile(r"\[\d+(?:[,–-]\s?\d+)*\]")
_TRAILING_MARKER_RE = re.compile(r"(?<=\w)[*†‡]+$")
_DOTTED_ACRONYM_RE = re.compile(r"(?:[A-Za-z]\.)+[A-Za-z]|Ph\.D")
_FILE_NAME_RE = re.compile(
    r"[\w.-]*\w\.(?:"
    + "|".join(sorted(rules.FILE_EXTENSIONS | rules.DOMAIN_SUFFIXES))
    + ")",
    re.IGNORECASE,
)
_LEADING_DASHES_RE = re.compile(r"^(-{1,2})(?=[A-Za-z])")
_URL_RE = re.compile(r"(?:https?://|ftp://|www\.)\S+", re.IGNORECASE)
_DASH_COMPOUND_RE = re.compile(r"(?<=\w)(?:—|–|--)(?=\w)")
_CODE_HINT_RE = re.compile(r"[/*{}=@~$]|(?<=\w)_(?=\w)|^\.\w|^-{1,2}[A-Za-z]")
_HYPHEN_VARIANTS = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "−": "-", "⁄": "/"})
_QUOTE_VARIANTS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "´": "'"})
_REMOVED_CHARACTERS = str.maketrans(
    "", "", rules.INVISIBLE_CHARACTERS + rules.SUPERSCRIPT_CHARACTERS + '"`™®'
)
_LABEL_WORDS = frozenset(
    [
        "option",
        "plan",
        "step",
        "section",
        "appendix",
        "part",
        "table",
        "figure",
        "type",
        "class",
        "group",
        "phase",
        "scenario",
        "question",
        "exercise",
        "example",
        "case",
        "answer",
        "choice",
    ]
)


# --------------------------------------------------------------------------- stage 1: characters


def _speak_degree_scale(match: re.Match[str]) -> str:
    return " " + rules.DEGREE_SCALE_NAMES[match.group(1)] + " "


def _spell_micro_units(text: str) -> str:
    """'5 µm' -> '5 micrometers' before NFKC turns the sign into the Greek letter 'mu'."""
    return _MICRO_UNIT_RE.sub(
        lambda match: f" micro{rules.MICRO_UNIT_NAMES[match.group(1)]} ", text
    )


def _replace_inline_symbols(text: str) -> str:
    for symbol, words in rules.INLINE_SYMBOLS.items():
        text = text.replace(symbol, f" {words} ")
    return text


def _spell_greek_letters(text: str) -> str:
    """'ε-constraint' -> 'epsilon constraint': the hyphen after a letter name is not spoken."""
    pieces = []
    skip_next_hyphen = False
    for character in text:
        if skip_next_hyphen and character == "-":
            skip_next_hyphen = False
            continue
        skip_next_hyphen = False
        name = unicodedata.name(character, "")
        if name.startswith("GREEK SMALL LETTER "):
            pieces.append(f" {name.removeprefix('GREEK SMALL LETTER ').lower()} ")
            skip_next_hyphen = True
        elif name.startswith("GREEK CAPITAL LETTER "):
            pieces.append(
                f" capital {name.removeprefix('GREEK CAPITAL LETTER ').lower()} "
            )
            skip_next_hyphen = True
        else:
            pieces.append(character)
    return "".join(pieces)


def _strip_markers(text: str) -> str:
    text = _CITATION_RE.sub("", text)
    return _TRAILING_MARKER_RE.sub("", text)


def _strip_leading_bullet(token: str) -> str:
    return token.lstrip(rules.BULLET_CHARACTERS)


def _speak_set_notation(piece: str) -> str:
    """'{j|dij' -> 'j such that dij'; '|K|' -> 'size of K'; braces are not spoken."""
    piece = piece.replace("{", "").replace("}", "")
    if "$" in piece or "/" in piece or "@" in piece:
        return piece
    piece = _CARDINALITY_RE.sub(r"size of \1", piece)
    return _SET_BAR_RE.sub(" such that ", piece)


def _clean_piece(piece: str) -> list[str]:
    if piece in rules.STANDALONE_SYMBOLS:
        return rules.STANDALONE_SYMBOLS[piece].split()
    piece = _speak_set_notation(piece)
    if " " in piece:
        return [token for part in piece.split() for token in _clean_piece(part)]
    piece = _strip_leading_bullet(_strip_markers(piece))
    has_content = any(character.isalnum() for character in piece)
    return [piece] if has_content else []


def clean_word(raw_word: str) -> list[str]:
    """Character-level cleanup of one source word; may return zero, one or several tokens."""
    text = _RING_DEGREE_RE.sub(_speak_degree_scale, raw_word)
    text = _spell_micro_units(text).translate(_REMOVED_CHARACTERS)
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_HYPHEN_VARIANTS).translate(_QUOTE_VARIANTS)
    text = text.translate(_REMOVED_CHARACTERS)
    text = _spell_greek_letters(_replace_inline_symbols(text))
    return [token for piece in text.split() for token in _clean_piece(piece)]


# --------------------------------------------------------------------------- stage 2: context


@dataclass(frozen=True)
class TokenContext:
    previous: str
    before_previous: str
    following: str


def _split_edges(token: str) -> tuple[str, str, str]:
    lead_match = _LEAD_RE.match(token)
    lead = lead_match.group(0) if lead_match else ""
    rest = token[len(lead) :]
    trail_match = _TRAIL_RE.search(rest)
    trail = trail_match.group(0) if trail_match else ""
    return lead, rest[: len(rest) - len(trail)], trail


def _core(token: str) -> str:
    return _split_edges(token)[1]


def _is_capitalized(token: str) -> bool:
    core = _split_edges(token)[1]
    return bool(core) and core[0].isupper()


def _is_numeric(token: str) -> bool:
    return bool(token) and _NUMBER_RE.fullmatch(_core(token)) is not None


def _starts_sentence(token: str) -> bool:
    return not token or _is_capitalized(token)


def _context_at(tokens: list[str], index: int) -> TokenContext:
    return TokenContext(
        previous=tokens[index - 1] if index >= 1 else "",
        before_previous=tokens[index - 2] if index >= 2 else "",
        following=tokens[index + 1] if index + 1 < len(tokens) else "",
    )


def _context_holds(when: rules.Context, context: TokenContext) -> bool:
    if when is rules.Context.ALWAYS:
        return True
    if when is rules.Context.BEFORE_DIGIT:
        return _split_edges(context.following)[1][:1].isdigit()
    if when is rules.Context.BEFORE_CAPITALIZED:
        return _is_capitalized(context.following)
    if when is rules.Context.FOLLOWED_BY_AL:
        return _core(context.following).lower() == "al"
    if when is rules.Context.PRECEDED_BY_ET:
        return _core(context.previous).lower() == "et"
    return (
        _is_numeric(context.previous)
        or _is_numeric(context.before_previous)
        or (not context.following and _is_capitalized(context.previous))
    )


def _match_case(source: str, words: str) -> str:
    if source[:1].isupper() and words[:1].islower():
        return words[0].upper() + words[1:]
    return words


def _find_abbreviation(core: str, trail: str) -> rules.AbbreviationRule | None:
    rule = rules.ABBREVIATIONS.get(core)
    if rule is None:
        candidate = rules.ABBREVIATIONS.get(core.lower())
        rule = candidate if candidate is not None and candidate.any_case else None
    if rule is None or (rule.period_required and not trail.startswith(".")):
        return None
    return rule


def _speak_abbreviation(
    lead: str, core: str, trail: str, context: TokenContext
) -> str | None:
    rule = _find_abbreviation(core, trail)
    if rule is None:
        return None
    for expansion in rule.expansions:
        if not _context_holds(expansion.when, context):
            continue
        keeps_period = (
            expansion.can_end_sentence
            and trail.startswith(".")
            and _starts_sentence(context.following)
        )
        remaining = trail if keeps_period or not trail.startswith(".") else trail[1:]
        return lead + _match_case(core, expansion.words) + remaining
    return None


def _speak_dotted_acronym(
    lead: str, core: str, trail: str, context: TokenContext
) -> str | None:
    """'U.S.' -> 'US', keeping the period only where a new sentence starts."""
    if not _DOTTED_ACRONYM_RE.fullmatch(core):
        return None
    keeps_period = trail.startswith(".") and _starts_sentence(context.following)
    remaining = trail if keeps_period or not trail.startswith(".") else trail[1:]
    return lead + core.replace(".", "") + remaining


def _speak_initial(
    lead: str, core: str, trail: str, context: TokenContext
) -> str | None:
    """'John F. Kennedy' -> 'John F Kennedy' so the initial's period is not a sentence end."""
    previous_core = _core(context.previous)
    is_initial = len(core) == 1 and core.isupper() and trail == "."
    follows_name = (
        _is_capitalized(context.previous)
        and context.previous == previous_core
        and previous_core.lower() not in _LABEL_WORDS
    )
    if is_initial and follows_name and _is_capitalized(context.following):
        return lead + core
    return None


# --------------------------------------------------------------------------- numeric forms


def _capitalized_month(month: int) -> str:
    return rules.MONTHS[month - 1].capitalize()


def _date_words(year: int, month: int, day: int) -> str | None:
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{_capitalized_month(month)} {numbers.ordinal_words(day)}, {numbers.year_words(year)}"


def _speak_iso_date(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", core)
    return _date_words(*map(int, match.groups())) if match else None


def _speak_us_date(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", core)
    if not match:
        return None
    month, day, year = map(int, match.groups())
    return _date_words(year, month, day)


def _speak_time(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", core)
    if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if minute == 0:
        return f"{numbers.cardinal_words(hour)} o'clock"
    minute_words = numbers.cardinal_words(minute)
    return (
        f"{numbers.cardinal_words(hour)} {'oh ' if minute < 10 else ''}{minute_words}"
    )


def _dotted_segments_words(version_text: str) -> str:
    return " point ".join(
        numbers.number_text_words(part) for part in version_text.split(".")
    )


def _speak_version(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(r"(?:v(\d+(?:\.\d+)*)|V(\d+(?:\.\d+)+))", core)
    if not match:
        return None
    return f"version {_dotted_segments_words(match.group(1) or match.group(2))}"


def _speak_dotted_number(core: str, context: TokenContext) -> str | None:
    if re.fullmatch(r"\d+(?:\.\d+){2,}", core):
        return _dotted_segments_words(core)
    return None


def _currency_words(symbol: str, amount_text: str, scale_word: str = "") -> str:
    major_singular, major_plural, minor_singular, minor_plural = rules.CURRENCIES[
        symbol
    ]
    whole_text, _, fraction_text = amount_text.replace(",", "").partition(".")
    if scale_word or len(fraction_text) not in (0, 2) or minor_plural is None:
        spoken = numbers.number_text_words(amount_text)
        return f"{spoken} {scale_word}".strip() + f" {major_plural}"
    major_value, minor_value = int(whole_text), int(fraction_text or 0)
    parts = []
    if major_value or not minor_value:
        noun = major_singular if major_value == 1 else major_plural
        parts.append(f"{numbers.cardinal_words(major_value)} {noun}")
    if minor_value:
        noun = minor_singular if minor_value == 1 else minor_plural
        parts.append(f"{numbers.cardinal_words(minor_value)} {noun}")
    return " ".join(parts)


def _speak_currency(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"([$€£¥])({_NUMBER})([kKmMbB]?)", core)
    if not match:
        return None
    symbol, amount_text, scale_letter = match.groups()
    return _currency_words(
        symbol, amount_text, rules.SCALE_SUFFIXES.get(scale_letter, "")
    )


def _signed(sign: str, spoken: str) -> str:
    return {"-": "minus ", "+": "plus "}.get(sign, "") + spoken


def _speak_percent(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"([-+]?)({_NUMBER})%(\+?)", core)
    if not match:
        return None
    sign, amount_text, plus = match.groups()
    spoken = _signed(sign, numbers.number_text_words(amount_text)) + " percent"
    return spoken + (" plus" if plus else "")


def _speak_ordinal(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", core, re.IGNORECASE)
    return numbers.ordinal_words(int(match.group(1))) if match else None


def _speak_range(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"({_NUMBER})[-–]({_NUMBER})", core)
    if not match:
        return None
    start, end = (numbers.number_text_words(text) for text in match.groups())
    return f"{start} to {end}"


def _speak_multiplier(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"({_NUMBER})[x×]", core)
    return f"{numbers.number_text_words(match.group(1))} times" if match else None


def _unit_words(unit: str, amount_text: str) -> str:
    singular, plural = rules.UNITS[unit]
    return singular if float(amount_text.replace(",", "")) == 1 else plural


def _speak_attached_unit(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"({_NUMBER})([A-Za-zµ°/]+)", core)
    if not match:
        return None
    amount_text, unit = match.groups()
    spoken_amount = numbers.number_text_words(amount_text)
    if unit in rules.UNITS:
        return f"{spoken_amount} {_unit_words(unit, amount_text)}"
    if unit == "k":
        return f"{spoken_amount} thousand"
    return None


def _speak_loose_unit(core: str, context: TokenContext) -> str | None:
    """'GB' after a separate number token: '5 GB' -> 'five gigabytes'."""
    is_loose_unit = core in rules.UNITS and core not in rules.ATTACHED_ONLY_UNITS
    if is_loose_unit and _is_numeric(context.previous):
        return _unit_words(core, _core(context.previous))
    return None


def _speak_hyphenated_number(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"({_NUMBER})-([A-Za-z][A-Za-z-]*)", core)
    if not match:
        return None
    return f"{numbers.number_text_words(match.group(1))}-{match.group(2)}"


def _speak_fraction(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(r"(\d+)/(\d+)", core)
    if not match:
        return None
    numerator, denominator = int(match.group(1)), int(match.group(2))
    if not (2 <= denominator <= 10 and 0 < numerator < denominator):
        return None
    name = "half" if denominator == 2 else numbers.ordinal_words(denominator)
    name = "quarter" if denominator == 4 else name
    plural = "halves" if name == "half" else name + "s"
    return f"{numbers.cardinal_words(numerator)} {name if numerator == 1 else plural}"


def _speak_trailing_plus(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"({_NUMBER})\+", core)
    return f"{numbers.number_text_words(match.group(1))} plus" if match else None


def _speak_approximate(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"~({_NUMBER})", core)
    return (
        f"approximately {numbers.number_text_words(match.group(1))}" if match else None
    )


def _speak_hash_number(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(r"#(\d+)", core)
    if not match:
        return None
    digits = match.group(1)
    return "number " + (
        numbers.digits_words(digits)
        if len(digits) >= 4
        else numbers.number_text_words(digits)
    )


def _is_year_context(amount: int, context: TokenContext) -> bool:
    if not 1100 <= amount <= 2099:
        return False
    previous_word = _core(context.previous).lower()
    day_after_month = _core(context.before_previous).lower() in rules.MONTHS
    return previous_word in rules.YEAR_PRECEDERS or (
        day_after_month and _is_numeric(context.previous)
    )


def _speak_inverse_unit(core: str, context: TokenContext) -> str | None:
    """'cm-1' -> 'inverse centimeters', 's-2' -> 'seconds to the minus two'."""
    match = _INVERSE_UNIT_RE.fullmatch(core)
    if not match or match.group(1) not in rules.UNITS:
        return None
    unit, exponent = match.groups()
    plural = rules.UNITS[unit][1]
    if exponent == "1":
        return f"inverse {plural}"
    return f"{plural} to the minus {numbers.number_text_words(exponent)}"


def _speak_power_of_ten(core: str, context: TokenContext) -> str | None:
    """'4.43 x 10-5' -> 'ten to the minus five': the minus survived as a range hyphen."""
    match = re.fullmatch(r"10-(\d+)", core)
    if not match or _core(context.previous).lower() != "times":
        return None
    return f"ten to the minus {numbers.number_text_words(match.group(1))}"


def _speak_plain_number(core: str, context: TokenContext) -> str | None:
    match = re.fullmatch(rf"([-+]?)({_NUMBER})", core)
    if not match:
        return None
    sign, amount_text = match.groups()
    previous_core = _core(context.previous)
    is_integer = amount_text.isdigit()
    if is_integer and not sign:
        amount = int(amount_text)
        if previous_core.lower() in rules.MONTHS and 1 <= amount <= 31:
            return numbers.ordinal_words(amount)
        if _is_year_context(amount, context):
            return numbers.year_words(amount)
        if previous_core in rules.IDENTIFIER_PREFIXES and amount >= 100:
            return numbers.digits_words(amount_text)
    return _signed(sign, numbers.number_text_words(amount_text))


_NUMERIC_SPEAKERS = (
    _speak_inverse_unit,
    _speak_power_of_ten,
    _speak_iso_date,
    _speak_us_date,
    _speak_time,
    _speak_version,
    _speak_currency,
    _speak_percent,
    _speak_ordinal,
    _speak_range,
    _speak_multiplier,
    _speak_attached_unit,
    _speak_hyphenated_number,
    _speak_fraction,
    _speak_trailing_plus,
    _speak_approximate,
    _speak_hash_number,
    _speak_dotted_number,
    _speak_loose_unit,
    _speak_plain_number,
)


def _speak_numeric(core: str, context: TokenContext) -> str | None:
    for speaker in _NUMERIC_SPEAKERS:
        spoken = speaker(core, context)
        if spoken is not None:
            return spoken
    return None


# --------------------------------------------------------------------------- code-ish tokens


def _strip_url(core: str) -> str:
    without_scheme = re.sub(r"^(?:https?://|ftp://)", "", core, flags=re.IGNORECASE)
    without_scheme = re.sub(r"^www\.", "", without_scheme, flags=re.IGNORECASE)
    host, _, path = re.split(r"[?#]", without_scheme)[0].partition("/")
    segments = [segment for segment in path.split("/") if segment]
    kept = segments[: rules.MAXIMUM_URL_PATH_SEGMENTS]
    return "/".join([host, *kept])


def _spell_code_symbols(text: str) -> str:
    text = _LEADING_DASHES_RE.sub(lambda match: "dash " * len(match.group(1)), text)
    text = "".join(rules.CODE_SYMBOLS.get(character, character) for character in text)
    text = text.replace("$", " dollar ")
    return numbers.spell_digit_runs(text)


def _spell_email(core: str) -> str:
    """Digits in addresses are read one by one: 'name.5833@x.org' is not 'five thousand ...'."""
    text = "".join(rules.CODE_SYMBOLS.get(character, character) for character in core)
    return re.sub(
        r"\d+", lambda match: " " + numbers.digits_words(match.group(0)) + " ", text
    )


def _looks_like_code(core: str) -> bool:
    return bool(
        _URL_RE.fullmatch(core)
        or _CODE_HINT_RE.search(core)
        or _FILE_NAME_RE.fullmatch(core)
    )


def _speak_code_like(core: str, context: TokenContext) -> str | None:
    if not _looks_like_code(core):
        return None
    if _URL_RE.fullmatch(core):
        core = _strip_url(core)
    if "@" in core:
        return " ".join(_spell_email(core).split())
    return " ".join(_spell_code_symbols(core).split())


def _speak_dash_compound(core: str, context: TokenContext) -> str | None:
    """'context—they' -> 'context, they': a spoken pause instead of a glued word."""
    parts = _DASH_COMPOUND_RE.split(core)
    if len(parts) < 2:
        return None
    spoken_parts = [_speak_core(part, context) or part for part in parts]
    return ", ".join(spoken_parts)


def _speak_chemical(core: str, context: TokenContext) -> str | None:
    return chemistry.speak_chemical_token(core)


def _speak_core(core: str, context: TokenContext) -> str | None:
    for speaker in (
        _speak_chemical,
        _speak_numeric,
        _speak_dash_compound,
        _speak_code_like,
    ):
        spoken = speaker(core, context)
        if spoken is not None:
            return spoken
    return None


# --------------------------------------------------------------------------- sequence


def _speak_token(
    token: str, context: TokenContext, pending_noun: str
) -> tuple[str, str]:
    """Return (spoken text, noun owed to the next token, e.g. 'dollars' after '$5 million')."""
    lead, core, trail = _split_edges(token)
    if not core:
        return token, ""
    if pending_noun and core.lower() in rules.SCALE_WORDS:
        return f"{lead}{core} {pending_noun}{trail}", ""
    currency_scale = re.fullmatch(rf"([$€£¥])({_NUMBER})", core)
    if currency_scale and _core(context.following).lower() in rules.SCALE_WORDS:
        major_plural = rules.CURRENCIES[currency_scale.group(1)][1]
        spoken = numbers.number_text_words(currency_scale.group(2))
        return f"{lead}{spoken}{trail}", major_plural
    for speaker in (_speak_abbreviation, _speak_dotted_acronym, _speak_initial):
        spoken = speaker(lead, core, trail, context)
        if spoken is not None:
            return spoken, ""
    spoken_core = _speak_core(core, context)
    return (token if spoken_core is None else f"{lead}{spoken_core}{trail}"), ""


def speak_sequence(tokens: list[str]) -> list[list[str]]:
    """Speak already-cleaned tokens; the result has one (possibly empty or longer) list per token."""
    spoken_tokens: list[list[str]] = []
    pending_noun = ""
    for index, token in enumerate(tokens):
        spoken, pending_noun = _speak_token(
            token, _context_at(tokens, index), pending_noun
        )
        spoken_tokens.append(spoken.split())
    return spoken_tokens


def _is_operand(word: str) -> bool:
    return len(word) <= 2 or any(character in word for character in "0123456789[]()")


def _speak_middle_dot(words: list[str], index: int) -> str:
    """A dot between operands is a product ('a[i] · b[i]'); between words it is a separator."""
    if 0 < index < len(words) - 1 and (
        _is_operand(words[index - 1]) or _is_operand(words[index + 1])
    ):
        return "times"
    return ""


def _rewrite_ellipses(words: list[str]) -> list[str]:
    """'. . .' and '. . . ,' runs -> 'and so on'; a lone middle dot between operands -> 'times'."""
    rewritten = list(words)
    index = 0
    while index < len(rewritten):
        end = index
        while end < len(rewritten) and rewritten[end] in _ELLIPSIS_DOTS:
            end += 1
        if end - index >= 3:
            rewritten[index] = "and so on"
            rewritten[index + 1 : end] = [""] * (end - index - 1)
            index = end
        elif end - index == 1 and rewritten[index] in ("·", "⋅", "∙"):
            rewritten[index] = _speak_middle_dot(rewritten, index)
            index += 1
        else:
            index = max(end, index + 1)
    return rewritten


def normalize_tokens(raw_words: list[str]) -> list[list[str]]:
    """Spoken tokens for each source word (same length and order as ``raw_words``)."""
    raw_words = chemistry.speak_chemical_words(
        _rewrite_ellipses(rewrite_citations(raw_words))
    )
    cleaned = [
        (word_index, token)
        for word_index, raw in enumerate(raw_words)
        for token in clean_word(raw)
    ]
    spoken = speak_sequence([token for _, token in cleaned])
    groups: list[list[str]] = [[] for _ in raw_words]
    for (word_index, _), tokens in zip(cleaned, spoken, strict=True):
        groups[word_index].extend(tokens)
    return groups


# --------------------------------------------------------------------------- public API


def normalize_text(text: str) -> str:
    """Plain text -> speakable text."""
    groups = normalize_tokens(text.split())
    return " ".join(token for group in groups for token in group)


def split_box(box: list[float], tokens: list[str]) -> list[list[float]]:
    """Cut ``box`` into contiguous vertical strips with widths proportional to token length.

    Why split instead of replicate: replicated boxes would highlight the whole source word for
    each of several tokens (a flicker with no progress), while strips sweep left to right like
    the speech and every strip stays inside the source word's box. The first strip starts at the
    exact source x0 and the last ends at the exact source x1, so no rounding drift.
    """
    if len(tokens) == 1:
        return [list(box)]
    x0, y0, x1, y1 = box
    total_length = sum(len(token) for token in tokens)
    boundaries = [x0]
    consumed = 0
    for token in tokens[:-1]:
        consumed += len(token)
        boundaries.append(x0 + (x1 - x0) * consumed / total_length)
    boundaries.append(x1)
    return [[left, y0, right, y1] for left, right in itertools.pairwise(boundaries)]


def normalize_words(
    source_words: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """Words with boxes -> (spoken_text, words) with exactly one box per spoken token."""
    groups = normalize_tokens([word["text"] for word in source_words])
    spoken_words: list[dict[str, Any]] = []
    for source_word, tokens in zip(source_words, groups, strict=True):
        if not tokens:
            continue
        for token, box in zip(
            tokens, split_box(source_word["bbox"], tokens), strict=True
        ):
            spoken_words.append({"text": token, "bbox": box})
    return " ".join(word["text"] for word in spoken_words), spoken_words


def needs_model_help(text: str) -> bool:
    """True when the text still holds math-like characters the rules cannot speak."""
    return any(character in rules.MATH_CHARACTERS for character in text)


@dataclass
class NormalizeStats:
    elements: int = 0
    elements_needing_model: int = 0
    tokens_before: int = 0
    tokens_after: int = 0
    tokens_changed: int = 0

    def as_meta(self) -> dict[str, int]:
        return {
            "elements": self.elements,
            "elements_needing_model": self.elements_needing_model,
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
            "tokens_changed": self.tokens_changed,
        }


def _words_match_spoken_text(words: list[dict[str, Any]], spoken_text: str) -> bool:
    return [word["text"] for word in words] == spoken_text.split()


def _normalize_draft(draft: dict[str, Any], stats: NormalizeStats) -> None:
    original = draft["spoken_text"]
    draft["text"] = (
        draft.get("text") or original
    )  # the manifest keeps the displayed text
    words = draft.get("words") or []
    source_tokens = original.split()
    if words and _words_match_spoken_text(words, original):
        spoken, new_words = normalize_words(words)
    else:
        spoken, new_words = normalize_text(original), []
    stats.elements += 1
    stats.tokens_before += len(source_tokens)
    stats.tokens_after += len(spoken.split())
    stats.tokens_changed += sum(
        1
        for source_token, tokens in zip(
            source_tokens, normalize_tokens(source_tokens), strict=True
        )
        if tokens != [source_token]
    )
    if needs_model_help(original):
        stats.elements_needing_model += 1
        draft["needs_model"] = True
    draft["spoken_text"], draft["words"] = spoken, new_words


def normalize_drafts(drafts: list[list[dict[str, Any]]]) -> NormalizeStats:
    """Normalize text, header and table drafts in place; formulas keep their formula speech."""
    stats = NormalizeStats()
    for page_drafts in drafts:
        for draft in page_drafts:
            if draft["type"] in SPEAKABLE_ELEMENT_TYPES:
                _normalize_draft(draft, stats)
    return stats
