import pytest
from backend.audioreader.eval.scoring import (
    combine_rule_score,
    has_commentary,
    has_digits,
    has_markup,
    is_length_sane,
    key_token_recall,
    normalize_for_match,
    score_text,
)


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("Hello,  World!", "hello world"),
        ("twenty-five  degrees", "twenty five degrees"),
        ("a_b; c.", "ab c"),
        ("", ""),
    ],
)
def test_normalize_for_match(raw: str, normalized: str) -> None:
    assert normalize_for_match(raw) == normalized


@pytest.mark.parametrize(
    ("expected", "got", "recall"),
    [
        ("x sub k", "x sub k", 1.0),
        ("x sub k", "x sub", pytest.approx(2 / 3)),
        ("x sub k", "unrelated", 0.0),
        ("", "anything", 1.0),
    ],
)
def test_key_token_recall(expected: str, got: str, recall: float) -> None:
    assert key_token_recall(expected, got) == recall


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("x sub k", False),
        ("x_k", True),
        ("x^2", True),
        ("{x}", True),
        ("$x", True),
        ("a\\b", True),
    ],
)
def test_has_markup(text: str, flagged: bool) -> None:
    assert has_markup(text) is flagged


@pytest.mark.parametrize(
    ("text", "flagged"), [("two", False), ("2", True), ("x2", True)]
)
def test_has_digits(text: str, flagged: bool) -> None:
    assert has_digits(text) is flagged


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("x sub k", False),
        ("Here is the spoken form: x", True),
        ("This means x equals one", True),
        ("Sure, x equals one", True),
        ("the sum over k", False),
    ],
)
def test_has_commentary(text: str, flagged: bool) -> None:
    assert has_commentary(text) is flagged


@pytest.mark.parametrize(
    ("expected", "got", "sane"),
    [
        ("a b c d", "a b c d", True),
        ("a b c d", "", False),
        ("a b", "a b c d e f g h i", False),
        ("", "", True),
        ("", "something", False),
    ],
)
def test_is_length_sane(expected: str, got: str, sane: bool) -> None:
    assert is_length_sane(expected, got) is sane


def test_combine_rule_score_scales_recall_by_clean_checks() -> None:
    assert combine_rule_score(0.9, (True, True, False)) == pytest.approx(0.6)


def test_score_text_perfect_match() -> None:
    score = score_text("x sub k", "x sub k")

    assert score.exact_match
    assert score.normalized_match
    assert score.rule_score == 1.0


def test_score_text_normalized_but_not_exact() -> None:
    score = score_text("Twenty-five degrees.", "twenty five degrees")

    assert not score.exact_match
    assert score.normalized_match


def test_score_text_penalizes_digits_and_markup() -> None:
    score = score_text("x squared", "x^2 squared")

    assert score.has_markup
    assert score.has_digits
    assert score.rule_score == pytest.approx(1 / 6)
