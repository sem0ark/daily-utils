import pytest
from backend.audioreader.ingest import cleanup
from backend.audioreader.ingest.normalize import normalize_text
from backend.audioreader.ingest.normalize_citations import rewrite_citations


def _draft(text: str, kind: str = "text", y0: float = 400.0) -> dict:
    words = [
        {"text": word, "bbox": [10.0 * i, y0, 10.0 * i + 9, y0 + 20]}
        for i, word in enumerate(text.split())
    ]
    return {
        "type": kind,
        "bbox": [0.0, y0, 500.0, y0 + 20],
        "spoken_text": text,
        "words": words,
    }


def test_join_hyphenated_words_keeps_box_and_invariant() -> None:
    draft = _draft("the emer- gency units")
    cleanup.clean_drafts([[draft]])
    assert draft["spoken_text"] == "the emergency units"
    assert len(draft["words"]) == len(draft["spoken_text"].split())


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("NSGA- II is", "NSGA-II is"),
        ("pre- and post-processing", "pre- and post-processing"),
        ("a well- known fact", "a wellknown fact"),
    ],
)
def test_hyphen_joining_rules(source: str, expected: str) -> None:
    draft = _draft(source)
    cleanup.clean_drafts([[draft]])
    assert draft["spoken_text"] == expected


def test_orcid_and_affiliation_digit_removed() -> None:
    draft = _draft(
        "Arkadii Semenov1[0009−0000−3150−1244], Zorica Stanimirović2[0001−5658−4111]"
    )
    cleanup.clean_drafts([[draft]])
    assert draft["spoken_text"] == "Arkadii Semenov, Zorica Stanimirović"


def test_running_header_and_page_numbers_removed() -> None:
    pages = [
        [
            _draft("A. Semenov et al.", y0=100),
            _draft(str(number), y0=100),
            _draft("Body text", y0=400),
        ]
        for number in range(2, 7)
    ]
    counters = cleanup.clean_drafts(pages)
    assert counters["furniture_removed"] == 10
    assert all([d["spoken_text"] for d in page] == ["Body text"] for page in pages)


def test_references_dropped_until_appendix() -> None:
    pages = [
        [
            _draft("Intro"),
            _draft("References", "header"),
            _draft("1. Foo, B.: Bar (2020)"),
        ],
        [_draft("2. Baz"), _draft("Appendix A", "header"), _draft("More")],
    ]
    cleanup.clean_drafts(pages)
    assert [d["spoken_text"] for d in pages[0]] == ["Intro"]
    assert [d["spoken_text"] for d in pages[1]] == ["Appendix A", "More"]


def test_references_kept_when_requested() -> None:
    pages = [[_draft("References", "header"), _draft("1. Foo")]]
    cleanup.clean_drafts(pages, skip_references=False)
    assert len(pages[0]) == 2


def test_algorithm_line_numbers_equation_numbers_and_sum_marker() -> None:
    page = [
        _draft("Algorithm 1 Total"),
        _draft("1: for each i do 2:"),
        _draft("(3)"),
        _draft("xki ≤"),
        _draft("X"),
    ]
    cleanup.clean_drafts([page])
    assert page[1]["spoken_text"] == "for each i do"
    assert page[2]["spoken_text"] == "equation 3"
    assert page[4]["spoken_text"] == "sum"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "introduced by Church and ReVelle [11] in 1974",
            "introduced by Church and ReVelle in nineteen seventy-four",
        ),
        (
            "we refer to [15], [17], and [31].",
            "we refer to references fifteen, seventeen, and thirty-one.",
        ),
        ("studied in [2].", "studied in reference two."),
        ("Church et al. [12], which", "Church and others which"),
        ("results [3–5] show", "results show"),
    ],
)
def test_citations(source: str, expected: str) -> None:
    assert normalize_text(source) == expected


def test_rewrite_citations_keeps_length() -> None:
    words = ["see", "[1],", "[2]", "and", "x"]
    assert len(rewrite_citations(words)) == len(words)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("ε-constraint method", "epsilon constraint method"),
        ("i ∈I and ∀k", "i in I and for all k"),
        ("|K| = 1", "size of K equals one"),
        ("{j ∈J|dij ≤R}", "j in J such that dij less than or equal to R"),
        ("{1, . . . , |K|}", "one, and so on size of K"),
        ("a[k] · b[k]", "a[k] times b[k]"),
        ("Hypervolume · Inverse", "Hypervolume Inverse"),
        ("4.43 × 10−5", "four point four three times ten to the minus five"),
        ("x ←0", "x is set to zero"),
        (
            "mail a.b.5833@uni.ac.rs",
            "mail a dot b dot five eight three three at uni dot ac dot rs",
        ),
    ],
)
def test_math_and_symbols(source: str, expected: str) -> None:
    assert " ".join(normalize_text(source).split()) == " ".join(expected.split())


def _page(*specs: tuple[str, str]) -> list[dict]:
    return [_draft(text, kind) for text, kind in specs]


def test_table_caption_and_cell_fragments_dropped() -> None:
    long_sentence = (
        "The average performance across all instances is summarized below in detail."
    )
    page = _page(
        ("Table 1: Performance metrics across instances.", "text"),
        ("Instance", "text"),
        ("Hypervolume (mean)", "text"),
        ("0.7506", "text"),
        ("a b, c d e", "table"),
        (long_sentence, "text"),
    )
    removed = cleanup.drop_tables_and_figures([page])
    assert removed == 5
    assert [d["spoken_text"] for d in page] == [long_sentence]


def test_figure_caption_drops_axis_labels_above_it() -> None:
    body = (
        "Each figure displays, for each algorithm, the region between best and worst."
    )
    page = _page(
        (body, "text"),
        ("Cost", "text"),
        ("Coverage", "text"),
        ("Fig. 1: Approximations of the Pareto front", "text"),
        (body, "text"),
    )
    cleanup.drop_tables_and_figures([page])
    assert [d["spoken_text"] for d in page] == [body, body]


@pytest.mark.parametrize(
    "prose",
    [
        "Table 1 shows the average performance across all instances of the study.",
        "Figure 2 presents the results of the experiments in this section.",
    ],
)
def test_prose_mentioning_tables_is_kept(prose: str) -> None:
    page = _page((prose, "text"))
    cleanup.drop_tables_and_figures([page])
    assert len(page) == 1


def test_graphics_kept_when_requested() -> None:
    page = _page(("Table 1: Caption text here.", "text"), ("x y", "table"))
    counters = cleanup.clean_drafts([page], skip_graphics=False)
    assert counters["graphic_elements_removed"] == 0
    assert len(page) == 2
