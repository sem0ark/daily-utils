from dataclasses import dataclass
from enum import StrEnum

from backend.audioreader.ingest.config_data import load_table

_SPEECH = load_table("speech")


class Context(StrEnum):
    ALWAYS = "always"
    BEFORE_DIGIT = "before_digit"  # next token starts with a digit
    BEFORE_CAPITALIZED = (
        "before_capitalized"  # next token starts with an upper-case letter
    )
    ADDRESS_END = "address_end"  # "123 Main St." or "Main St." at the end of the text
    FOLLOWED_BY_AL = "followed_by_al"  # "et" in "et al."
    PRECEDED_BY_ET = "preceded_by_et"  # "al." in "et al."


@dataclass(frozen=True)
class Expansion:
    words: str
    when: Context = Context.ALWAYS
    # Keep the source period when the next token starts a new sentence, so "..., etc. The next"
    # still ends a sentence while "Dr. Smith" never creates a false one.
    can_end_sentence: bool = False


@dataclass(frozen=True)
class AbbreviationRule:
    """Expansions are tried in order; the first whose context holds wins, else the token stays."""

    expansions: tuple[Expansion, ...]
    period_required: bool = True
    any_case: bool = False  # also match the lower-cased key ("E.g." / "ETC.")


def _rule(
    words: str,
    when: Context = Context.ALWAYS,
    *,
    can_end_sentence: bool = False,
    period_required: bool = True,
    any_case: bool = False,
) -> AbbreviationRule:
    return AbbreviationRule(
        (Expansion(words, when, can_end_sentence),), period_required, any_case
    )


def _title(words: str) -> AbbreviationRule:
    return _rule(words, Context.BEFORE_CAPITALIZED)


def _numbered(words: str) -> AbbreviationRule:
    return _rule(words, Context.BEFORE_DIGIT)


def _street(address_words: str, title_words: str | None) -> AbbreviationRule:
    expansions = [Expansion(address_words, Context.ADDRESS_END, can_end_sentence=True)]
    if title_words:
        expansions.append(Expansion(title_words, Context.BEFORE_CAPITALIZED))
    return AbbreviationRule(tuple(expansions))


# Keys are the token core without its trailing period ("e.g", "Dr", "w/").
ABBREVIATIONS: dict[str, AbbreviationRule] = {
    "e.g": _rule("for example", any_case=True),
    "i.e": _rule("that is", any_case=True),
    "etc": _rule("et cetera", can_end_sentence=True, any_case=True),
    "vs": _rule("versus", period_required=False, any_case=True),
    "approx": _rule("approximately", any_case=True),
    "cf": _rule("compare", any_case=True),
    "viz": _rule("namely", any_case=True),
    "incl": _rule("including", any_case=True),
    "excl": _rule("excluding", any_case=True),
    "avg": _rule("average", any_case=True),
    "dept": _rule("department", any_case=True),
    "govt": _rule("government", any_case=True),
    "ca": _numbered("circa"),
    "et": _rule("and", Context.FOLLOWED_BY_AL, period_required=False),
    "al": _rule("others", Context.PRECEDED_BY_ET, can_end_sentence=True),
    "a.m": _rule("A M", can_end_sentence=True, any_case=True),
    "p.m": _rule("P M", can_end_sentence=True, any_case=True),
    "w/": _rule("with", period_required=False, any_case=True),
    "w/o": _rule("without", period_required=False, any_case=True),
    "b/w": _rule("between", period_required=False, any_case=True),
    "n/a": _rule("not applicable", period_required=False, any_case=True),
    "c/o": _rule("care of", period_required=False, any_case=True),
    "and/or": _rule("and or", period_required=False, any_case=True),
    # Titles: only before a capitalized name.
    "Dr": _street("Drive", "Doctor"),
    "Mr": _title("Mister"),
    "Mrs": _title("Missus"),
    "Ms": _title("Miz"),
    "Prof": _title("Professor"),
    "Gen": _title("General"),
    "Sen": _title("Senator"),
    "Gov": _title("Governor"),
    "Rev": _title("Reverend"),
    "Capt": _title("Captain"),
    "Sgt": _title("Sergeant"),
    "Lt": _title("Lieutenant"),
    "Mt": _title("Mount"),
    "Jr": _rule("Junior"),
    "Sr": _rule("Senior"),
    "St": _street("Street", "Saint"),
    "Ave": _street("Avenue", None),
    "Blvd": _street("Boulevard", None),
    "Rd": _street("Road", None),
    # Company suffixes.
    "Inc": _rule("Incorporated", can_end_sentence=True),
    "Ltd": _rule("Limited", can_end_sentence=True),
    "Corp": _rule("Corporation", can_end_sentence=True),
    "Co": _rule("Company", can_end_sentence=True),
    "Univ": _rule("University"),
    # References: only before a number.
    "Fig": _numbered("Figure"),
    "Figs": _numbered("Figures"),
    "Sec": _numbered("Section"),
    "Secs": _numbered("Sections"),
    "Eq": _numbered("Equation"),
    "Eqs": _numbered("Equations"),
    "Ch": _numbered("Chapter"),
    "Vol": _numbered("Volume"),
    "Vols": _numbered("Volumes"),
    "Ref": _numbered("Reference"),
    "Refs": _numbered("References"),
    "No": _numbered("Number"),
    "Nos": _numbered("Numbers"),
    "pp": _numbered("pages"),
    "p": _numbered("page"),
    "Jan": _numbered("January"),
    "Feb": _numbered("February"),
    "Apr": _numbered("April"),
    "Jun": _numbered("June"),
    "Jul": _numbered("July"),
    "Aug": _numbered("August"),
    "Sep": _numbered("September"),
    "Sept": _numbered("September"),
    "Oct": _numbered("October"),
    "Nov": _numbered("November"),
    "Dec": _numbered("December"),
}

MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]

# Words after which a four-digit number is read as a year ("in 1999") rather than a cardinal.
YEAR_PRECEDERS = frozenset(
    [
        "in",
        "since",
        "by",
        "from",
        "until",
        "till",
        "during",
        "before",
        "after",
        "of",
        "year",
        "early",
        "late",
        "mid",
        "circa",
        "around",
        "between",
        "through",
    ]
) | frozenset(MONTHS)

# Acronyms whose following number is an identifier read digit by digit ("ISO 8601").
IDENTIFIER_PREFIXES = frozenset(
    ["ISO", "RFC", "HTTP", "IEEE", "ASTM", "PEP", "CVE", "ID"]
)

SCALE_WORDS = frozenset({"thousand", "million", "billion", "trillion"})
SCALE_SUFFIXES = {
    "k": "thousand",
    "K": "thousand",
    "m": "million",
    "M": "million",
    "b": "billion",
    "B": "billion",
}

# symbol: (major singular, major plural, minor singular, minor plural)
CURRENCIES: dict[str, tuple[str, str, str | None, str | None]] = {
    symbol: tuple(names) for symbol, names in _SPEECH["currencies"].items()
}

# Units after a number ("5 GB", "100ms"): singular, plural. Case-sensitive on purpose (MB vs Mb).
UNITS: dict[str, tuple[str, str]] = {
    unit: tuple(names) for unit, names in _SPEECH["units"].items()
}
# Short units that are only units when glued to the number ("5s"), never as a separate token.
ATTACHED_ONLY_UNITS = frozenset(_SPEECH["attached_only_units"])

# Whole-token replacements applied before the context rules.
STANDALONE_SYMBOLS: dict[str, str] = _SPEECH["standalone_symbols"]
# Single characters replaced anywhere inside a token (padded with spaces).
INLINE_SYMBOLS: dict[str, str] = _SPEECH["inline_symbols"]
MICRO_UNIT_NAMES: dict[str, str] = _SPEECH["micro_unit_names"]
DEGREE_SCALE_NAMES: dict[str, str] = _SPEECH["degree_scale_names"]
BULLET_CHARACTERS = "•●▪▫◦‣⁃■□◆◇○·∙"
SUPERSCRIPT_CHARACTERS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
INVISIBLE_CHARACTERS = (
    "\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\ufe0f"
    "\u202a\u202b\u202c\u202d\u202e"
)
FOOTNOTE_MARKER_CHARACTERS = "*†‡™®"
# Characters that make a token math rather than prose: left for the LLM / formula speaker.
MATH_CHARACTERS = "\\^∑∫∂∇∈∉⊂⊆∪∩∀∃"

# How code-ish characters are spoken inside file names, paths, URLs and flags.
CODE_SYMBOLS: dict[str, str] = _SPEECH["code_symbols"]
FILE_EXTENSIONS = frozenset(_SPEECH["file_extensions"])
DOMAIN_SUFFIXES = frozenset(_SPEECH["domain_suffixes"])
MAXIMUM_URL_PATH_SEGMENTS = 3
