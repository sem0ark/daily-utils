import pytest
from backend.audioreader.eval.cases import EvalCase
from backend.audioreader.eval.split import holdout_identifiers, select_split


def _case(identifier: str, category: str) -> EvalCase:
    return EvalCase(identifier, "synthetic", category, [], "x", "x", [])


def _cases() -> list[EvalCase]:
    equations = [_case(f"equation-{number}", "equation") for number in range(10)]
    chemicals = [_case(f"chemical-{number}", "chemical") for number in range(10)]
    return [*equations, *chemicals, _case("lonely", "edge")]


def test_split_is_deterministic_and_order_independent() -> None:
    cases = _cases()

    first = holdout_identifiers(cases)
    second = holdout_identifiers(list(reversed(cases)))

    assert first == second


def test_split_is_stratified_by_category() -> None:
    holdout = holdout_identifiers(_cases())

    assert sum(1 for name in holdout if name.startswith("equation")) == 3
    assert sum(1 for name in holdout if name.startswith("chemical")) == 3


def test_single_case_category_stays_in_tune() -> None:
    assert "lonely" not in holdout_identifiers(_cases())


def test_tune_and_holdout_partition_all_cases() -> None:
    cases = _cases()

    tune = select_split(cases, "tune")
    holdout = select_split(cases, "holdout")

    assert len(tune) + len(holdout) == len(cases)
    assert {case.identifier for case in tune}.isdisjoint(
        {case.identifier for case in holdout}
    )


def test_all_split_returns_every_case() -> None:
    cases = _cases()

    assert select_split(cases, "all") == cases


@pytest.mark.parametrize("split_name", ["tune", "holdout"])
def test_select_split_keeps_document_order(split_name: str) -> None:
    cases = _cases()

    selected = select_split(cases, split_name)

    assert selected == [case for case in cases if case in selected]
