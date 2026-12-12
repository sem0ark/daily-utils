import statistics
from dataclasses import asdict
from datetime import UTC, datetime

from backend.audioreader.eval.runner import (
    CallRecord,
    CaseResult,
    latency_summary,
    metrics_by_category,
    metrics_for,
    rank_failures,
)

_WORST_FAILURE_COUNT = 10


def _case_entry(result: CaseResult) -> dict:
    return {
        "id": result.case.identifier,
        "source": result.case.source,
        "category": result.case.category,
        "tags": result.case.tags,
        "batch": result.batch_index,
        "input": result.case.formula,
        "expected": result.case.expected,
        "got": result.got,
        "llm_score": None if result.llm_score is None else asdict(result.llm_score),
        "baseline": result.baseline,
        "baseline_score": asdict(result.baseline_score),
    }


def call_summary(records: list[CallRecord]) -> dict:
    valid_records = [record for record in records if record.is_valid]
    prompt_tokens = [record.approximate_prompt_tokens for record in records]
    return {
        "call_count": len(records),
        "valid_call_rate": len(valid_records) / len(records) if records else 0.0,
        "valid_case_rate": (
            sum(record.case_count for record in valid_records)
            / sum(record.case_count for record in records)
            if records
            else 0.0
        ),
        "retried_call_count": sum(
            1 for record in valid_records if (record.attempt_count or 1) > 1
        ),
        "latency_seconds": latency_summary(records),
        "approximate_prompt_tokens": {
            "min": min(prompt_tokens, default=0),
            "max": max(prompt_tokens, default=0),
        },
        "errors": [record.error for record in records if record.error],
    }


def _length_summary(results: list[CaseResult]) -> dict:
    ratios = [result.llm_score.length_ratio for result in results if result.llm_score]
    return {
        "median_output_to_expected_word_ratio": (
            statistics.median(ratios) if ratios else None
        ),
        "maximum_output_to_expected_word_ratio": max(ratios, default=None),
    }


def build_report(
    model: str,
    reasoning_effort: str,
    concurrency: int,
    records: list[CallRecord],
    results: list[CaseResult],
) -> dict:
    worst = rank_failures(results, _WORST_FAILURE_COUNT)
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": model,
        "reasoning_effort": reasoning_effort,
        "concurrency": concurrency,
        "calls": call_summary(records),
        "length": _length_summary(results),
        "overall": metrics_for(results),
        "by_category": metrics_by_category(results),
        "worst_failures": [_case_entry(result) for result in worst],
        "cases": [_case_entry(result) for result in results],
    }


def _percent(value: float) -> str:
    return f"{value * 100:.0f}%"


def _seconds(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}s"


def _category_row(category: str, metrics: dict) -> str:
    cells = [
        category,
        str(metrics["case_count"]),
        _percent(metrics["llm_normalized_match"]),
        _percent(metrics["llm_exact_match"]),
        f"{metrics['llm_rule_score']:.2f}",
        _percent(metrics["baseline_normalized_match"]),
        f"{metrics['baseline_rule_score']:.2f}",
    ]
    return "| " + " | ".join(cells) + " |"


def _failure_block(entry: dict) -> list[str]:
    return [
        f"- `{entry['id']}` ({entry['category']})",
        f"  - input: `{entry['input']}`",
        f"  - expected: {entry['expected']}",
        f"  - got: {entry['got']}",
        f"  - baseline: {entry['baseline']}",
    ]


def render_markdown(report: dict) -> str:
    calls = report["calls"]
    latency = calls["latency_seconds"]
    overall = report["overall"]
    lines = [
        f"# Formula speaker evaluation ({report['model']}, effort {report['reasoning_effort']})",
        "",
        (
            f"Generated {report['generated_at']}; {overall['case_count']} cases, "
            f"{calls['call_count']} calls, concurrency {report['concurrency']}."
        ),
        "",
        (
            f"- valid calls: {_percent(calls['valid_call_rate'])}; valid cases: "
            f"{_percent(calls['valid_case_rate'])}; retried calls: {calls['retried_call_count']}"
        ),
        (
            f"- latency per call: min {_seconds(latency['min'])}, median {_seconds(latency['median'])}, "
            f"p95 {_seconds(latency['p95'])}, max {_seconds(latency['max'])}, total {_seconds(latency['total'])}"
        ),
        (
            f"- approximate prompt tokens per call: {calls['approximate_prompt_tokens']['min']}"
            f" to {calls['approximate_prompt_tokens']['max']}"
        ),
        (
            f"- LLM: exact {_percent(overall['llm_exact_match'])}, normalized "
            f"{_percent(overall['llm_normalized_match'])}, rule score {overall['llm_rule_score']:.2f}"
        ),
        (
            f"- rule-based speaker: exact {_percent(overall['baseline_exact_match'])}, normalized "
            f"{_percent(overall['baseline_normalized_match'])}, rule score {overall['baseline_rule_score']:.2f}"
        ),
        (
            f"- LLM residual markup {_percent(overall['llm_markup_rate'])}, digits "
            f"{_percent(overall['llm_digit_rate'])}, commentary {_percent(overall['llm_commentary_rate'])}, "
            f"length outliers {_percent(overall['llm_length_insane_rate'])}"
        ),
        "",
        "## By category",
        "",
        "| category | cases | LLM norm | LLM exact | LLM rule | base norm | base rule |",
        "|---|---|---|---|---|---|---|",
        *[
            _category_row(category, metrics)
            for category, metrics in report["by_category"].items()
        ],
        "",
        "## Worst failures",
        "",
        *[line for entry in report["worst_failures"] for line in _failure_block(entry)],
        "",
    ]
    if calls["errors"]:
        lines += [
            "## Call errors",
            "",
            *[f"- {error}" for error in calls["errors"]],
            "",
        ]
    return "\n".join(lines)
