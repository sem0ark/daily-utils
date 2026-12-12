from backend.audioreader.eval.cases import EvalCase
from backend.audioreader.eval.compare import (
    BLIND_LABELS,
    ModelRun,
    build_blind,
    build_comparison,
    context_excerpt,
    shuffled_labels,
)
from backend.audioreader.eval.runner import CaseBatch, plan_batches, run_batches
from backend.audioreader.llm.client import StringListCompletion

MODELS = ["model-a", "model-b", "model-c"]


def _case(identifier: str) -> EvalCase:
    return EvalCase(identifier, "doc", "equation", [], "x", "ex", ["word " * 60])


def _speaker(batch: CaseBatch) -> StringListCompletion:
    return StringListCompletion(["got" for _ in batch.cases], 1.5, 200, 1)


def _runs(cases: list[EvalCase]) -> list[ModelRun]:
    runs = []
    for model in MODELS:
        for run_number in (1, 2):
            records, results = run_batches(plan_batches(cases), _speaker, 1)
            runs.append(ModelRun(model, "low", run_number, records, results))
    return runs


def test_context_excerpt_is_limited_to_forty_words() -> None:
    assert len(context_excerpt(_case("a")).split()) == 40


def test_shuffled_labels_are_deterministic_and_a_permutation() -> None:
    first = shuffled_labels("case-1", MODELS)
    second = shuffled_labels("case-1", MODELS)

    assert first == second
    assert sorted(first.values()) == list(BLIND_LABELS)


def test_build_comparison_collects_two_runs_per_model() -> None:
    cases = [_case("a"), _case("b")]

    entries = build_comparison(cases, _runs(cases))

    assert entries[0]["outputs"]["model-b"] == ["got", "got"]
    assert entries[0]["latencies"]["model-c"] == [1.5, 1.5]


def test_blind_entries_hide_model_names_and_key_restores_them() -> None:
    cases = [_case("a")]
    entries = build_comparison(cases, _runs(cases))

    blind_entries, key = build_blind(entries)

    assert "model" not in str(blind_entries)
    assert sorted(blind_entries[0]["outputs"]) == list(BLIND_LABELS)
    assert sorted(key["a"].values()) == MODELS
    assert "latencies" not in blind_entries[0]
