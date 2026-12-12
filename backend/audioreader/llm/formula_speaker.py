import json
from dataclasses import dataclass

import httpx

from backend.audioreader.llm.client import (
    ITEMS_KEY,
    StringListCompletion,
    complete_string_list,
)
from backend.audioreader.llm.settings import LlmSettings

MAXIMUM_FORMULAS_PER_CALL = 20
MINIMUM_CONTEXT_WORDS = 100
MAXIMUM_CONTEXT_WORDS = 200
NO_CONTEXT_MARKER = "none"

SYSTEM_PROMPT = """\
You convert mathematical, chemical, unit and code fragments extracted from scientific PDFs into natural spoken English for a text-to-speech reader.

You receive (1) the previous paragraphs of the document as context, or the word "none" at the start of a document, and (2) a numbered list of fragments. The context only helps you disambiguate (for example whether "V4+" is an ion or "x" a multiplication); never speak it.

Rules:
1. Return exactly one string per fragment, in the same order. Never merge, split, skip or add items; the array length equals the number of fragments.
2. Output plain spoken words only: no LaTeX, no markdown, no brackets, no symbols, no digits, no commentary. Commas and periods are allowed for phrasing. Say everything that is written and nothing that is not: never drop a charge, index, power, operator or algorithm statement, and never add units, explanations, or "times" between juxtaposed symbols (u_i v_j is "u sub i v sub j").
3. Numbers are words: "one hundred forty-five", "zero point zero five", "four point four three times ten to the minus five", "ninety-five percent".
4. Symbols: = "equals", < "is less than", > "is greater than", <= "is less than or equal to", >= "is greater than or equal to", != "is not equal to", && "and", || "or", ~ or approx "approximately", +/- "plus or minus", \\times "times", \\in "in", \\notin "is not in", \\forall "for all", \\exists "there exists", \\cup "union", \\cap "intersection", \\nabla "nabla", an assignment arrow "is set to", a braced list {a, b} "the set a, b", an ellipsis "dot dot dot". Never say "open parenthesis" or "bracket"; say "the quantity" only for a parenthesized sub-expression that is then raised to a power, multiplied or otherwise acted on, and nothing for plain grouping of values, pairs or intervals. Name Greek letters. "squared" and "cubed" for powers two and three, otherwise "to the power n". Fractions "a over b", "the square root of", |K| for a set "the size of K", |x| for a number "the absolute value of x". A matrix is "the matrix with rows a, b; c, d". An interval [a, b] is "the interval from a to b", a pair (a, b) "the pair a, b". Font commands such as \\mathbf are not spoken. A lone superscript like ^{1} is "superscript one".
5. Subscripts and array indices are spoken as "sub": x_{ki} and a[k][i] are both "x sub k i". Sums and products: "the sum over k in K of", "the sum from i equals one to n of". Function arguments stay explicit: L(k) is "L of k". Equation numbers such as (3) become "equation three". Bibliographic markers such as [15] or [10-13] become an empty string.
6. Chemistry: speak compounds by name, never by letters: P2O5 "phosphorus pentoxide", B2O3 "boron trioxide", BaO "barium oxide", SiO2 "silicon dioxide", NaCl "sodium chloride". Glass compositions read each percentage then name; a dash between components is a pause, a real subtraction keeps "minus"; "mol%" is "mole percent", said once at the unit's position; no unit if none is written. Unknown formulas use element names and number words. Ions are element name plus charge, for anions too: V4+ "vanadium four plus", O2- "oxygen two minus"; polyatomic ions use their own name without charge words: PO4 3- "phosphate", NO3- "nitrate". Arrows are "yields". Only sample codes, term symbols and structural units stay letter by letter: BPV0 "B P V zero", BO3 "B O three", 2B2g "two B two g".
7. Units are spelled out: S/cm "siemens per centimeter", cm-1 "inverse centimeters", mm3 "cubic millimeters", mm3/(N m) "cubic millimeters per newton meter".
8. Algorithm line numbers are omitted, but every statement is spoken once, in its original order, one sentence per statement. A hyphen directly before a formula is a bond, not "minus". Code and identifiers: underscores become spaces and names are spoken as words, not spelled; "--flag" is "dash dash flag", "/" "slash", "~" "tilde", "." "dot".
9. Only a purely decorative fragment or a citation marker produces an empty string; any fragment with symbols, numbers or words is spoken.\
"""

_EXAMPLES = (
    (
        [],
        [
            r"\hat{\beta}_j = \frac{1}{n}\sum_{i=1}^{n} z_{ij}\,w[i] \quad (3)",
            r"|a_i| \le \epsilon\;\forall i \in \{1,\ldots,m\}",
            "T[i][j] != 0",
            "[3, 4]",
        ],
        [
            "beta hat sub j equals one over n, the sum from i equals one to n of z sub i j w sub i, equation three",
            "the absolute value of a sub i is less than or equal to epsilon, for all i in the set one, dot dot dot, m",
            "T sub i j is not equal to zero",
            "",
        ],
    ),
    (
        [
            (
                "Glasses were prepared by melting reagent-grade powders at 1100 °C. The nominal "
                "compositions and the redox behaviour of the titanium centres are given below."
            )
        ],
        [
            "35K2O–15MgO–50B2O3 (mol%)",
            "TiO2 → Ti4+ + 2O2−",
            "GS2",
        ],
        [
            "thirty-five potassium oxide, fifteen magnesium oxide, fifty boron trioxide, mole percent",
            "titanium dioxide yields titanium four plus plus two oxygen two minus",
            "G S two",
        ],
    ),
)


@dataclass(frozen=True)
class FormulaSpeech:
    spoken: list[str]
    completions: list[StringListCompletion]


def _is_wordlike(word: str) -> bool:
    return any(character.isalpha() for character in word)


def _wordlike_words(paragraph: str) -> list[str]:
    return [word for word in paragraph.split() if _is_wordlike(word)]


def select_context_words(
    previous_paragraphs: list[str],
    minimum_words: int = MINIMUM_CONTEXT_WORDS,
    maximum_words: int = MAXIMUM_CONTEXT_WORDS,
) -> list[str]:
    """Words of the nearest preceding paragraphs, in document order.

    Only words with at least one letter count and survive. Paragraphs are taken
    backwards (nearest first) until ``minimum_words`` is reached; the total is capped
    at ``maximum_words`` by keeping the trailing words of the oldest paragraph taken,
    so the cut falls on a word boundary and the nearest text is never lost.
    """
    selected_groups: list[list[str]] = []
    collected_count = 0
    for paragraph in reversed(previous_paragraphs):
        if collected_count >= minimum_words:
            break
        words = _wordlike_words(paragraph)
        selected_groups.append(words)
        collected_count += len(words)
    words_in_order = [word for group in reversed(selected_groups) for word in group]
    return words_in_order[-maximum_words:]


def format_context(previous_paragraphs: list[str]) -> str:
    words = select_context_words(previous_paragraphs)
    return " ".join(words) if words else NO_CONTEXT_MARKER


def _single_line(formula: str) -> str:
    return " ".join(formula.split())


def _format_user_message(context: str, formulas: list[str]) -> str:
    numbered_lines = [
        f"{number}. {_single_line(formula)}"
        for number, formula in enumerate(formulas, start=1)
    ]
    return "\n".join(
        [
            "Context:",
            context,
            "",
            f"Fragments ({len(formulas)}):",
            *numbered_lines,
        ]
    )


def _example_messages() -> list[dict[str, str]]:
    messages = []
    for previous_paragraphs, formulas, spoken in _EXAMPLES:
        user_content = _format_user_message(
            format_context(previous_paragraphs), formulas
        )
        assistant_content = json.dumps({ITEMS_KEY: spoken})
        messages.append({"role": "user", "content": user_content})
        messages.append({"role": "assistant", "content": assistant_content})
    return messages


def build_messages(
    previous_paragraphs: list[str], formulas: list[str]
) -> list[dict[str, str]]:
    """Messages after the system prompt: two worked examples as user/assistant turns, then the task.

    Example turns demonstrate the exact input layout and the JSON output shape, and
    cannot be mistaken for instructions the way examples inside the system prompt can.
    """
    task = {
        "role": "user",
        "content": _format_user_message(format_context(previous_paragraphs), formulas),
    }
    return [*_example_messages(), task]


def split_batches(
    formulas: list[str], batch_size: int = MAXIMUM_FORMULAS_PER_CALL
) -> list[list[str]]:
    return [
        formulas[start : start + batch_size]
        for start in range(0, len(formulas), batch_size)
    ]


def speak_formula_batch(
    settings: LlmSettings,
    http_client: httpx.Client,
    previous_paragraphs: list[str],
    formulas: list[str],
) -> StringListCompletion:
    return complete_string_list(
        settings,
        http_client,
        SYSTEM_PROMPT,
        build_messages(previous_paragraphs, formulas),
        expected_length=len(formulas),
    )


def speak_formulas(
    settings: LlmSettings,
    http_client: httpx.Client,
    previous_paragraphs: list[str],
    formulas: list[str],
) -> FormulaSpeech:
    completions = [
        speak_formula_batch(settings, http_client, previous_paragraphs, batch)
        for batch in split_batches(formulas)
    ]
    spoken = [item for completion in completions for item in completion.items]
    return FormulaSpeech(spoken, completions)
