import argparse
import dataclasses
import json
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import httpx

from backend.audioreader.eval.cases import EvalCase, discover_case_paths, load_cases
from backend.audioreader.eval.report import build_report, render_markdown
from backend.audioreader.eval.runner import CaseBatch, plan_batches, run_batches
from backend.audioreader.eval.split import SPLIT_NAMES, select_split
from backend.audioreader.llm.client import StringListCompletion, create_http_client
from backend.audioreader.llm.formula_speaker import speak_formula_batch
from backend.audioreader.llm.settings import LlmSettings

RUNS_DIRECTORY = Path(__file__).resolve().parent / "runs"
_DEFAULT_CONCURRENCY = 2
_MAXIMUM_CONCURRENCY = 4


def _parse_arguments(arguments: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m backend.audioreader.eval")
    parser.add_argument(
        "--cases", type=Path, nargs="*", help="case files (default: all)"
    )
    parser.add_argument(
        "--split",
        choices=SPLIT_NAMES,
        default="all",
        help="stratified tune/holdout split by a stable id hash (default: all)",
    )
    parser.add_argument("--limit", type=int, help="use only the first N cases")
    parser.add_argument("--model", help="override the model name")
    parser.add_argument("--concurrency", type=int, default=_DEFAULT_CONCURRENCY)
    parser.add_argument(
        "--output", type=Path, help="report path (.json); a .md is written beside it"
    )
    return parser.parse_args(arguments)


def select_cases(
    paths: list[Path] | None, limit: int | None, split_name: str = "all"
) -> list[EvalCase]:
    cases = select_split(load_cases(paths or discover_case_paths()), split_name)
    return cases[:limit] if limit else cases


def _default_output_path(now: datetime) -> Path:
    return RUNS_DIRECTORY / f"run-{now.strftime('%Y%m%d-%H%M%S')}.json"


def speak_case_batch(
    settings: LlmSettings, http_client: httpx.Client, batch: CaseBatch
) -> StringListCompletion:
    return speak_formula_batch(
        settings,
        http_client,
        batch.previous_paragraphs,
        [case.formula for case in batch.cases],
    )


def _write_report(report: dict, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    output_path.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")


def main(arguments: list[str] | None = None) -> int:
    options = _parse_arguments(arguments)
    concurrency = min(max(1, options.concurrency), _MAXIMUM_CONCURRENCY)
    settings = LlmSettings.from_env()
    if options.model:
        settings = dataclasses.replace(settings, model=options.model)
    batches = plan_batches(select_cases(options.cases, options.limit, options.split))
    with create_http_client(settings) as http_client:
        records, results = run_batches(
            batches, partial(speak_case_batch, settings, http_client), concurrency
        )
    report = build_report(
        settings.model, settings.reasoning_effort, concurrency, records, results
    )
    output_path = options.output or _default_output_path(datetime.now(UTC))
    _write_report(report, output_path)
    print(render_markdown(report))
    print(f"report: {output_path}")
    return 0
