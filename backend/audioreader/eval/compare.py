import argparse
import dataclasses
import json
import random
from functools import partial
from pathlib import Path

from backend.audioreader.eval.cases import EvalCase
from backend.audioreader.eval.cli import RUNS_DIRECTORY, select_cases, speak_case_batch
from backend.audioreader.eval.report import call_summary
from backend.audioreader.eval.runner import (
    CallRecord,
    CaseResult,
    metrics_for,
    plan_batches,
    run_batches,
)
from backend.audioreader.llm.client import create_http_client
from backend.audioreader.llm.formula_speaker import format_context
from backend.audioreader.llm.settings import LlmSettings

_MODEL_PLAN = (
    ("gpt-6-luna-2026-09-22", "low"),
    ("gpt-5.6-luna-2026-07-09", "low"),
    # "none" is the lowest effort this deployment accepts; its default is high.
    ("gpt-5.6-luna-2026-07-09-reasoning", "none"),
)
_RUNS_PER_MODEL = 2
BLIND_LABELS = "ABC"
_CONTEXT_EXCERPT_WORDS = 40


@dataclasses.dataclass(frozen=True)
class ModelRun:
    model: str
    reasoning_effort: str
    run_number: int
    records: list[CallRecord]
    results: list[CaseResult]


def context_excerpt(case: EvalCase) -> str:
    words = format_context(case.previous_paragraphs).split()
    return " ".join(words[-_CONTEXT_EXCERPT_WORDS:])


def _execute_model_run(
    base_settings: LlmSettings,
    model: str,
    reasoning_effort: str,
    run_number: int,
    cases: list[EvalCase],
    concurrency: int,
) -> ModelRun:
    settings = dataclasses.replace(
        base_settings, model=model, reasoning_effort=reasoning_effort
    )
    with create_http_client(settings) as http_client:
        records, results = run_batches(
            plan_batches(cases),
            partial(speak_case_batch, settings, http_client),
            concurrency,
        )
    return ModelRun(model, reasoning_effort, run_number, records, results)


def _latency_by_batch(run: ModelRun) -> dict[int, float | None]:
    return {record.batch_index: record.latency_seconds for record in run.records}


def _comparison_entry(case: EvalCase, runs: list[ModelRun]) -> dict:
    outputs: dict[str, list[str | None]] = {}
    latencies: dict[str, list[float | None]] = {}
    for run in sorted(runs, key=lambda item: item.run_number):
        result = next(r for r in run.results if r.case.identifier == case.identifier)
        outputs.setdefault(run.model, []).append(result.got)
        latencies.setdefault(run.model, []).append(
            _latency_by_batch(run)[result.batch_index]
        )
    return {
        "case_id": case.identifier,
        "category": case.category,
        "input": case.formula,
        "expected": case.expected,
        "context_excerpt": context_excerpt(case),
        "outputs": outputs,
        "latencies": latencies,
    }


def build_comparison(cases: list[EvalCase], runs: list[ModelRun]) -> list[dict]:
    return [_comparison_entry(case, runs) for case in cases]


def shuffled_labels(case_id: str, models: list[str]) -> dict[str, str]:
    """Model -> blind label, shuffled deterministically per case."""
    order = list(models)
    random.Random(case_id).shuffle(order)
    return {model: BLIND_LABELS[position] for position, model in enumerate(order)}


def _blind_entry(entry: dict) -> tuple[dict, dict[str, str]]:
    labels = shuffled_labels(entry["case_id"], list(entry["outputs"]))
    blind_outputs = {labels[model]: runs for model, runs in entry["outputs"].items()}
    blind = {
        key: entry[key]
        for key in ("case_id", "category", "input", "expected", "context_excerpt")
    }
    blind["outputs"] = dict(sorted(blind_outputs.items()))
    return blind, {label: model for model, label in labels.items()}


def build_blind(comparison: list[dict]) -> tuple[list[dict], dict[str, dict[str, str]]]:
    blind_entries = []
    key: dict[str, dict[str, str]] = {}
    for entry in comparison:
        blind, entry_key = _blind_entry(entry)
        blind_entries.append(blind)
        key[entry["case_id"]] = dict(sorted(entry_key.items()))
    return blind_entries, key


def _model_row(model: str, runs: list[ModelRun]) -> str:
    own_runs = [run for run in runs if run.model == model]
    records = [record for run in own_runs for record in run.records]
    results = [result for run in own_runs for result in run.results]
    calls = call_summary(records)
    metrics = metrics_for(results)
    latency = calls["latency_seconds"]
    cells = [
        model,
        own_runs[0].reasoning_effort,
        f"{calls['valid_call_rate'] * 100:.0f}%",
        f"{metrics['llm_normalized_match'] * 100:.1f}%",
        f"{metrics['llm_exact_match'] * 100:.1f}%",
        f"{metrics['llm_rule_score']:.3f}",
        _seconds(latency["median"]),
        _seconds(latency["p95"]),
    ]
    return "| " + " | ".join(cells) + " |"


def _seconds(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}s"


def _render_summary(runs: list[ModelRun], case_count: int) -> str:
    models = list(dict.fromkeys(run.model for run in runs))
    return "\n".join(
        [
            "# Model comparison (automatic metrics only)",
            "",
            (
                f"{case_count} cases, {_RUNS_PER_MODEL} runs per model, same batching "
                "(at most 20 formulas per call)."
            ),
            "",
            "| model | effort | valid calls | normalized match | exact match | rule score | latency p50 | latency p95 |",
            "|---|---|---|---|---|---|---|---|",
            *[_model_row(model, runs) for model in models],
            "",
        ]
    )


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.audioreader.eval.compare")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--limit", type=int)
    options = parser.parse_args(arguments)
    concurrency = min(max(1, options.concurrency), 4)
    cases = select_cases(None, options.limit)
    base_settings = LlmSettings.from_env()
    runs = [
        _execute_model_run(base_settings, model, effort, run_number, cases, concurrency)
        for model, effort in _MODEL_PLAN
        for run_number in range(1, _RUNS_PER_MODEL + 1)
    ]
    comparison = build_comparison(cases, runs)
    blind_entries, key = build_blind(comparison)
    _write_json(RUNS_DIRECTORY / "model_comparison.json", comparison)
    _write_json(RUNS_DIRECTORY / "model_comparison_blind.json", blind_entries)
    _write_json(RUNS_DIRECTORY / "model_comparison_key.json", key)
    summary = _render_summary(runs, len(cases))
    (RUNS_DIRECTORY / "model_comparison.md").write_text(summary, encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
