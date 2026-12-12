import re

_ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = [
    "_",
    "_",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
]
_SCALES = (
    (10**12, "trillion"),
    (10**9, "billion"),
    (10**6, "million"),
    (1000, "thousand"),
)
_IRREGULAR_ORDINALS = {
    "one": "first",
    "two": "second",
    "three": "third",
    "five": "fifth",
    "eight": "eighth",
    "nine": "ninth",
    "twelve": "twelfth",
}
MAXIMUM_CARDINAL = 10**15 - 1
MAXIMUM_DIGITS_AS_CARDINAL = 15
_DIGIT_RUN_RE = re.compile(r"\d+")


def _below_thousand(value: int) -> str:
    hundreds, remainder = divmod(value, 100)
    parts = []
    if hundreds:
        parts.append(f"{_ONES[hundreds]} hundred")
    if remainder >= 20:
        tens, ones = divmod(remainder, 10)
        parts.append(_TENS[tens] + (f"-{_ONES[ones]}" if ones else ""))
    elif remainder or not parts:
        parts.append(_ONES[remainder])
    return " ".join(parts)


def cardinal_words(value: int) -> str:
    """'1234' -> 'one thousand two hundred thirty-four'; negatives get 'minus'."""
    if value < 0:
        return "minus " + cardinal_words(-value)
    if value > MAXIMUM_CARDINAL:
        return digits_words(str(value))
    parts = []
    for scale_value, scale_name in _SCALES:
        count, value = divmod(value, scale_value)
        if count:
            parts.append(f"{_below_thousand(count)} {scale_name}")
    if value or not parts:
        parts.append(_below_thousand(value))
    return " ".join(parts)


def digits_words(digits: str) -> str:
    """Digit-by-digit reading, for identifiers, leading zeros and fractional parts."""
    return " ".join(_ONES[int(digit)] for digit in digits if digit.isdigit())


def ordinal_words(value: int) -> str:
    """21 -> 'twenty-first'."""
    words = cardinal_words(value)
    head, separator, last = words.replace("-", " - ").rpartition(" ")
    last = last.strip()
    if last in _IRREGULAR_ORDINALS:
        last = _IRREGULAR_ORDINALS[last]
    elif last.endswith("y"):
        last = last[:-1] + "ieth"
    else:
        last += "th"
    return (head + separator + last).replace(" - ", "-")


def year_words(value: int) -> str:
    """1984 -> 'nineteen eighty-four'; 2005 -> 'two thousand five' (readable as a cardinal)."""
    if not 1100 <= value <= 2099 or 2000 <= value <= 2009:
        return cardinal_words(value)
    high, low = divmod(value, 100)
    if low == 0:
        return f"{cardinal_words(high)} hundred"
    if low < 10:
        return f"{cardinal_words(high)} oh {_ONES[low]}"
    return f"{cardinal_words(high)} {cardinal_words(low)}"


def number_text_words(number_text: str) -> str:
    """Words for '1,234.5' / '007' / '0.05'; leading zeros and huge integers are read digit by digit."""
    cleaned = number_text.replace(",", "")
    whole, _, fraction = cleaned.partition(".")
    has_leading_zero = len(whole) > 1 and whole.startswith("0")
    if has_leading_zero or len(whole) > MAXIMUM_DIGITS_AS_CARDINAL:
        spoken = digits_words(whole)
    else:
        spoken = cardinal_words(int(whole or "0"))
    if "." in cleaned:
        spoken += " point " + digits_words(fraction) if fraction else ""
    return spoken


def spell_digit_runs(text: str) -> str:
    """Replace every digit run inside ``text`` by words (keeps outputs free of bare numbers)."""
    return _DIGIT_RUN_RE.sub(
        lambda match: " " + number_text_words(match.group(0)) + " ", text
    )
