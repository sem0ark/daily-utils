import collections
from pathlib import Path

import pytest
from backend.audioreader.contracts import Manifest
from backend.audioreader.ingest import finalize, native, normalize, pdf, spoken_numbers

TEXT_CASES = [
    # abbreviations
    ("see e.g. the docs", "see for example the docs"),
    ("(e.g., this)", "(for example, this)"),
    ("E.g. this", "For example this"),
    ("that is, i.e. this", "that is, that is this"),
    ("apples, pears, etc. and more", "apples, pears, et cetera and more"),
    ("apples, pears, etc. Then more", "apples, pears, et cetera. Then more"),
    ("and so on, etc.", "and so on, et cetera."),
    ("A vs. B", "A versus B"),
    ("approx. 5 items", "approximately five items"),
    ("cf. Smith", "compare Smith"),
    ("Smith et al. found it", "Smith and others found it"),
    ("by Smith et al.", "by Smith and others."),
    ("Dr. Smith agreed", "Doctor Smith agreed"),
    ("Mr. Jones and Mrs. Jones", "Mister Jones and Missus Jones"),
    ("123 Elm Dr. Springfield", "one hundred twenty-three Elm Drive. Springfield"),
    ("we live on Elm Dr.", "we live on Elm Drive."),
    ("the Dr. said no", "the Dr. said no"),
    ("St. Louis is nice", "Saint Louis is nice"),
    ("12 Main St. now", "twelve Main Street now"),
    ("Fig. 3 shows", "Figure three shows"),
    ("Fig. shows", "Fig. shows"),
    ("Sec. 4.2 explains", "Section four point two explains"),
    ("No. 5 wins", "Number five wins"),
    ("No. I disagree", "No. I disagree"),
    ("pp. 5-10", "pages five to ten"),
    ("ACME Inc. Then we left", "ACME Incorporated. Then we left"),
    ("ACME Inc. and Co. left", "ACME Incorporated and Company left"),
    ("at 10 a.m. sharp", "at ten A M sharp"),
    ("Jan. 5 is cold", "January five is cold"),
    ("send w/ care, w/o fuss", "send with care, without fuss"),
    ("this and/or that", "this and or that"),
    ("N/A", "Not applicable"),
    ("the U.S. economy", "the US economy"),
    ("the U.S. The end", "the US. The end"),
    ("John F. Kennedy", "John F Kennedy"),
    ("Plan A. Then B", "Plan A. Then B"),
    # numbers
    (
        "1,234,567 users",
        "one million two hundred thirty-four thousand five hundred sixty-seven users",
    ),
    ("3.5 and 0.05", "three point five and zero point zero five"),
    ("50% of 12.5%", "fifty percent of twelve point five percent"),
    ("50 % more", "fifty percent more"),
    ("80%+", "eighty percent plus"),
    ("6+ years", "six plus years"),
    ("$5", "five dollars"),
    ("$1.50 or $1", "one dollar fifty cents or one dollar"),
    ("$0.99", "ninety-nine cents"),
    ("$5 million", "five million dollars"),
    ("$2.5M", "two point five million dollars"),
    ("€20 and £3", "twenty euros and three pounds"),
    ("1st 2nd 3rd 4th 21st", "first second third fourth twenty-first"),
    ("2024-01-15", "January fifteenth, twenty twenty-four"),
    ("12/31/2024", "December thirty-first, twenty twenty-four"),
    ("13/45/2024", "thirteen slash forty-five slash two thousand twenty-four"),
    ("in 1999 and 2005", "in nineteen ninety-nine and two thousand five"),
    ("on December 12, 2026", "on December twelfth, twenty twenty-six"),
    ("it cost 2000 total", "it cost two thousand total"),
    ("at 10:30 or 9:05 or 12:00", "at ten thirty or nine oh five or twelve o'clock"),
    (
        "v2.1 and v2.1.3 and v8",
        "version two point one and version two point one point three and version eight",
    ),
    ("1.2.3", "one point two point three"),
    ("3.5x and 10x", "three point five times and ten times"),
    ("5 GB, 1 GB, 100ms", "five gigabytes, one gigabyte, one hundred milliseconds"),
    ("72°F", "seventy-two degrees Fahrenheit"),
    ("5s", "five seconds"),
    ("100 km/h", "one hundred kilometers per hour"),
    ("5k users", "five thousand users"),
    ("1/2 and 3/4", "one half and three quarters"),
    ("2-3 and 100–1,000", "two to three and one hundred to one thousand"),
    ("24-hour", "twenty-four-hour"),
    ("-5 and +5", "minus five and plus five"),
    ("~5 items", "approximately five items"),
    ("ISO 8601", "ISO eight six zero one"),
    ("see #12345 and #7", "see number one two three four five and number seven"),
    ("007", "zero zero seven"),
    ("1.1: Intro", "one point one: Intro"),
    ("GPT-4 and S3", "GPT-4 and S3"),
    # symbols, markers, unicode
    ("Tom & Jerry", "Tom and Jerry"),
    ("a + b = c", "a plus b equals c"),
    ("x < y > z", "x less than y greater than z"),
    ("A → B ≥ C", "A to B greater than or equal to C"),
    ("3 × 4", "three times four"),
    ("© 2024", "copyright two thousand twenty-four"),
    ("• First • Second", "First Second"),
    ("•Item", "Item"),
    ("— – | ...", ""),
    (
        "text[1] and [2,3] and [4-6] done",
        "text and references two, three and four to six done",
    ),
    ("word* and word† and word™", "word and word and word"),
    ("word¹ and m²", "word and m"),
    ("ﬁne ﬂow oﬃce", "fine flow office"),
    (
        "non breaking and soft­hyphen and zero\u200bwidth",
        "non breaking and softhyphen and zerowidth",
    ),
    ("“quoted” and ‘single’ don’t", "quoted and 'single' don't"),
    ("α and β", "alpha and beta"),
    # hyphen / slash / code-ish
    ("multi-agent state-of-the-art", "multi-agent state-of-the-art"),
    ("context—they and 2020–present", "context, they and two thousand twenty, present"),
    (
        "input/output and request/response",
        "input slash output and request slash response",
    ),
    ("CI/CD", "CI slash CD"),
    ("24/7", "twenty-four slash seven"),
    (
        "CLAUDE.md and main.py and Node.js",
        "CLAUDE dot md and main dot py and Node dot js",
    ),
    (
        ".claude/rules/ and ~/.claude.json",
        "dot claude slash rules slash and tilde slash dot claude dot json",
    ),
    ("tool_use and stop_reason:", "tool use and stop reason:"),
    ("--resume and -p", "dash dash resume and dash p"),
    (
        "https://www.example.com/a/b/c/d/e?x=1",
        "example dot com slash a slash b slash c",
    ),
    ("mail me@example.org now", "mail me at example dot org now"),
    ("/memory and /compact", "slash memory and slash compact"),
    ("**/*.test.tsx", "star star slash star dot test dot tsx"),
    ("CLAUDE_HEADLESS=true", "CLAUDE HEADLESS equals true"),
    ("API REST HTTP JSON", "API REST HTTP JSON"),
    # edge cases
    ("", ""),
    ("   ", ""),
    ("plain words only.", "plain words only."),
]


@pytest.mark.parametrize(("source", "expected"), TEXT_CASES)
def test_normalize_text(source: str, expected: str):
    assert normalize.normalize_text(source) == expected


@pytest.mark.parametrize(("source", "expected"), TEXT_CASES)
def test_normalize_text_is_idempotent(source: str, expected: str):
    once = normalize.normalize_text(source)

    assert normalize.normalize_text(once) == once


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "zero"),
        (13, "thirteen"),
        (21, "twenty-one"),
        (100, "one hundred"),
        (1001, "one thousand one"),
        (
            12_345_678,
            "twelve million three hundred forty-five thousand six hundred seventy-eight",
        ),
        (-5, "minus five"),
    ],
)
def test_cardinal_words(value: int, expected: str):
    assert spoken_numbers.cardinal_words(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1, "first"),
        (2, "second"),
        (11, "eleventh"),
        (12, "twelfth"),
        (20, "twentieth"),
        (23, "twenty-third"),
        (100, "one hundredth"),
    ],
)
def test_ordinal_words(value: int, expected: str):
    assert spoken_numbers.ordinal_words(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1984, "nineteen eighty-four"),
        (1900, "nineteen hundred"),
        (1905, "nineteen oh five"),
        (2026, "twenty twenty-six"),
        (2000, "two thousand"),
    ],
)
def test_year_words(value: int, expected: str):
    assert spoken_numbers.year_words(value) == expected


# --------------------------------------------------------------------------- word boxes


def _word(text: str, x0: float, x1: float) -> dict:
    return {"text": text, "bbox": [x0, 10.0, x1, 20.0]}


def test_single_token_keeps_its_box():
    words = [_word("Hello", 0, 100)]

    spoken, mapped = normalize.normalize_words(words)

    assert (spoken, mapped) == ("Hello", words)


def test_expansion_splits_box_in_proportion_to_token_length():
    words = [_word("e.g.,", 100, 200)]

    spoken, mapped = normalize.normalize_words(words)

    assert spoken == "for, example," or spoken == "for example,"
    assert mapped[0]["bbox"][0] == 100
    assert mapped[-1]["bbox"][2] == 200
    assert mapped[0]["bbox"][2] == mapped[1]["bbox"][0]
    # "for" (3 chars) vs "example," (8 chars)
    assert mapped[0]["bbox"][2] == pytest.approx(100 + 100 * 3 / 11)


def test_deleted_word_leaves_no_orphan_box():
    words = [_word("•", 0, 10), _word("Item", 12, 50)]

    spoken, mapped = normalize.normalize_words(words)

    assert spoken == "Item"
    assert mapped == [words[1]]


def test_all_words_deleted_gives_empty_speech():
    spoken, mapped = normalize.normalize_words([_word("•", 0, 10), _word("—", 12, 20)])

    assert (spoken, mapped) == ("", [])


def test_words_and_text_paths_agree():
    texts = [
        "Dr.",
        "Smith",
        "paid",
        "$5",
        "million",
        "(e.g.,",
        "50%)",
        "•",
        "tool_use.",
    ]
    words = [
        _word(text, index * 50.0, index * 50.0 + 40.0)
        for index, text in enumerate(texts)
    ]

    spoken, mapped = normalize.normalize_words(words)

    assert spoken == normalize.normalize_text(" ".join(texts))
    assert [word["text"] for word in mapped] == spoken.split()


def test_mapped_boxes_stay_inside_source_box_and_are_ordered():
    words = [_word("1,234.5%", 0, 80), _word("https://a.io/x/y", 90, 200)]

    _, mapped = normalize.normalize_words(words)

    xs = [word["bbox"][0] for word in mapped]
    assert all(word["bbox"][0] < word["bbox"][2] for word in mapped)
    assert xs == sorted(xs)
    assert min(xs) == 0 and max(word["bbox"][2] for word in mapped) == 200
    assert all(word["bbox"][2] <= 80 or word["bbox"][0] >= 90 for word in mapped)


# --------------------------------------------------------------------------- drafts


def test_normalize_drafts_keeps_original_text_and_word_invariant():
    draft = {
        "type": "text",
        "bbox": [0, 0, 100, 20],
        "text": "e.g. 50%",
        "spoken_text": "e.g. 50%",
        "words": [_word("e.g.", 0, 40), _word("50%", 50, 90)],
    }

    stats = normalize.normalize_drafts([[draft]])

    assert draft["text"] == "e.g. 50%"
    assert draft["spoken_text"] == "for example fifty percent"
    assert len(draft["words"]) == len(draft["spoken_text"].split()) == 4
    assert stats.tokens_changed == 2


def test_normalize_drafts_text_path_clears_words_and_skips_formulas():
    text_draft = {
        "type": "text",
        "bbox": [0, 0, 1, 1],
        "text": "x",
        "spoken_text": "5 GB",
        "words": [],
    }
    formula_draft = {
        "type": "formula",
        "bbox": [0, 0, 1, 1],
        "text": "x",
        "spoken_text": "x plus 5",
        "words": [],
    }

    normalize.normalize_drafts([[text_draft, formula_draft]])

    assert text_draft["spoken_text"] == "five gigabytes"
    assert formula_draft["spoken_text"] == "x plus 5"


def test_math_leftovers_are_flagged_for_the_model():
    draft = {
        "type": "text",
        "bbox": [0, 0, 1, 1],
        "text": "a",
        "spoken_text": r"see \alpha^2",
        "words": [],
    }

    stats = normalize.normalize_drafts([[draft]])

    assert stats.elements_needing_model == 1
    assert draft["needs_model"] is True


# --------------------------------------------------------------------------- real document


def _native_drafts(sample_pdf_path: Path) -> list[list[dict]]:
    document = pdf.open_pdf(sample_pdf_path)
    try:
        return native.build_drafts(pdf.extract_anchors(document)), [
            (page.rect.width, page.rect.height) for page in document
        ]
    finally:
        document.close()


def test_fixture_manifest_stays_valid_and_idempotent(sample_pdf_path: Path):
    drafts, sizes = _native_drafts(sample_pdf_path)
    originals = [[draft["spoken_text"] for draft in page] for page in drafts]
    had_words = [[bool(draft["words"]) for draft in page] for page in drafts]

    stats = normalize.normalize_drafts(drafts)
    manifest = finalize.assemble_manifest("doc", "Title", sizes, drafts)
    finalize.check_invariants(Manifest.model_validate(manifest.model_dump()))

    elements = [element for page in manifest.pages for element in page.elements]
    assert stats.tokens_changed > 0
    kept_words = [flag for page in had_words for flag in page]
    assert sum(kept_words) > 30
    for draft, had in zip(
        (d for page in drafts for d in page), kept_words, strict=True
    ):
        assert bool(draft["words"]) == had or not draft["spoken_text"].strip()
    assert all(
        not element.words or len(element.words) == len(element.spoken_text.split())
        for element in elements
    )
    for page_drafts, page_originals in zip(drafts, originals, strict=True):
        for draft, original in zip(page_drafts, page_originals, strict=True):
            assert (
                normalize.normalize_text(draft["spoken_text"]) == draft["spoken_text"]
            )
            assert draft["text"] == original


def test_fixture_has_no_leftover_noise_tokens(sample_pdf_path: Path):
    drafts, _ = _native_drafts(sample_pdf_path)
    normalize.normalize_drafts(drafts)

    spoken = " ".join(draft["spoken_text"] for page in drafts for draft in page)

    for noise in ("•", "e.g.", "&", "_", "—", "%", "https://"):
        assert noise not in spoken


def test_fixture_transformed_token_report(sample_pdf_path: Path):
    drafts, _ = _native_drafts(sample_pdf_path)
    counts: collections.Counter[tuple[str, str]] = collections.Counter()
    for page in drafts:
        for draft in page:
            source_tokens = draft["spoken_text"].split()
            for source, tokens in zip(
                source_tokens, normalize.normalize_tokens(source_tokens), strict=True
            ):
                if tokens != [source]:
                    counts[(source, " ".join(tokens))] += 1

    assert counts
    print("TOP TRANSFORMS", counts.most_common(25))


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "at 450 ◦C and 5 µm",
            "at four hundred fifty degrees Celsius and five micrometers",
        ),
        ("peak at 1200 cm−1,", "peak at one thousand two hundred inverse centimeters,"),
        ("glass V9 and V0", "glass V9 and V0"),
        ("rate 10 s−1", "rate ten inverse seconds"),
    ],
)
def test_scientific_units_and_sample_codes(source: str, expected: str) -> None:
    assert normalize.normalize_text(source) == expected
