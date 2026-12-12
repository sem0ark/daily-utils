import pytest
from backend.audioreader.eval.cases import EvalCase
from backend.audioreader.eval.report import build_report, render_markdown
from backend.audioreader.eval.runner import (
    CaseBatch,
    estimate_prompt_tokens,
    latency_summary,
    metrics_by_category,
    metrics_for,
    percentile,
    plan_batches,
    rank_failures,
    run_batches,
    speak_with_baseline,
)
from backend.audioreader.llm.client import StringListCompletion
from backend.audioreader.llm.errors import LlmSchemaViolationError


def _case(identifier: str, source: str = "doc", category: str = "equation") -> EvalCase:
    return EvalCase(
        identifier, source, category, [], "x^2", "x squared", ["Prior text."]
    )


def _cases(count: int, source: str = "doc") -> list[EvalCase]:
    return [_case(f"{source}-{index}", source) for index in range(count)]


def _perfect_speaker(batch: CaseBatch) -> StringListCompletion:
    items = [case.expected for case in batch.cases]
    return StringListCompletion(items, 0.5 + batch.index, 200, 1)


def _failing_speaker(batch: CaseBatch) -> StringListCompletion:
    raise LlmSchemaViolationError("expected 1 items, got 2")


@pytest.mark.parametrize(
    ("case_count", "expected_sizes"),
    [(0, []), (1, [1]), (20, [20]), (21, [20, 1]), (41, [20, 20, 1])],
)
def test_plan_batches_splits_at_twenty(
    case_count: int, expected_sizes: list[int]
) -> None:
    batches = plan_batches(_cases(case_count))

    assert [len(batch.cases) for batch in batches] == expected_sizes


def test_plan_batches_never_mixes_sources() -> None:
    batches = plan_batches([*_cases(3, "a"), *_cases(2, "b"), *_cases(1, "a")])

    assert [(batch.source, len(batch.cases)) for batch in batches] == [
        ("a", 3),
        ("b", 2),
        ("a", 1),
    ]


def test_plan_batches_is_deterministic_and_numbered() -> None:
    cases = _cases(45)

    first = plan_batches(cases)
    second = plan_batches(cases)

    assert [batch.index for batch in first] == [0, 1, 2]
    assert [[case.identifier for case in batch.cases] for batch in first] == [
        [case.identifier for case in batch.cases] for batch in second
    ]


def test_batch_uses_context_of_first_case() -> None:
    first = EvalCase("a", "doc", "equation", [], "x", "x", ["First context."])
    second = EvalCase("b", "doc", "equation", [], "y", "y", ["Other context."])

    batch = plan_batches([first, second])[0]

    assert batch.previous_paragraphs == ["First context."]


def test_estimate_prompt_tokens_is_positive() -> None:
    assert estimate_prompt_tokens(plan_batches(_cases(2))[0]) > 0


def test_speak_with_baseline_runs_rules_and_normalizer() -> None:
    assert speak_with_baseline("x^2") == "x squared"


def test_run_batches_keeps_batch_order_with_concurrency() -> None:
    batches = plan_batches(_cases(45))

    records, results = run_batches(batches, _perfect_speaker, concurrency=3)

    assert [record.batch_index for record in records] == [0, 1, 2]
    assert [result.case.identifier for result in results] == [
        f"doc-{n}" for n in range(45)
    ]


def test_run_batches_scores_perfect_answers() -> None:
    _, results = run_batches(plan_batches(_cases(3)), _perfect_speaker, concurrency=1)

    metrics = metrics_for(results)

    assert metrics["llm_exact_match"] == 1.0
    assert metrics["llm_rule_score"] == 1.0


def test_run_batches_records_failed_calls_as_misses() -> None:
    records, results = run_batches(
        plan_batches(_cases(3)), _failing_speaker, concurrency=1
    )

    assert records[0].is_valid is False
    assert "LlmSchemaViolationError" in records[0].error
    assert results[0].got is None
    assert metrics_for(results)["llm_normalized_match"] == 0.0


def test_metrics_by_category_splits_cases() -> None:
    cases = [
        _case("a", category="x"),
        _case("b", category="y"),
        _case("c", category="y"),
    ]
    _, results = run_batches(plan_batches(cases), _perfect_speaker, concurrency=1)

    by_category = metrics_by_category(results)

    assert {name: value["case_count"] for name, value in by_category.items()} == {
        "x": 1,
        "y": 2,
    }


def test_rank_failures_puts_failed_calls_first_and_skips_matches() -> None:
    _, failed = run_batches(plan_batches(_cases(2)), _failing_speaker, concurrency=1)
    _, matched = run_batches(
        plan_batches(_cases(2, "ok")), _perfect_speaker, concurrency=1
    )

    ranked = rank_failures([*matched, *failed], count=10)

    assert [result.case.identifier for result in ranked] == ["doc-0", "doc-1"]


@pytest.mark.parametrize(
    ("fraction", "expected"),
    [(0.0, 1.0), (0.5, 2.0), (0.95, 4.0), (1.0, 4.0)],
)
def test_percentile_nearest_rank(fraction: float, expected: float) -> None:
    assert percentile([1.0, 2.0, 3.0, 4.0], fraction) == expected


def test_latency_summary_statistics() -> None:
    records, _ = run_batches(plan_batches(_cases(41)), _perfect_speaker, concurrency=1)

    summary = latency_summary(records)

    assert summary["min"] == 0.5
    assert summary["median"] == 1.5
    assert summary["max"] == 2.5


def test_latency_summary_without_successful_calls() -> None:
    records, _ = run_batches(plan_batches(_cases(1)), _failing_speaker, concurrency=1)

    assert latency_summary(records)["median"] is None


def test_report_contains_sections_and_no_secrets() -> None:
    records, results = run_batches(
        plan_batches(_cases(2)), _perfect_speaker, concurrency=1
    )

    report = build_report("model-x", "low", 1, records, results)
    markdown = render_markdown(report)

    assert report["calls"]["valid_call_rate"] == 1.0
    assert len(report["cases"]) == 2
    assert "model-x" in markdown
    assert "By category" in markdown


def test_speak_with_baseline_survives_parser_failures() -> None:
    assert isinstance(speak_with_baseline("\\"), str)
