import math
import statistics
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial

from backend.audioreader.eval.cases import EvalCase
from backend.audioreader.eval.scoring import TextScore, score_text
from backend.audioreader.ingest.formulas import speak_latex
from backend.audioreader.ingest.normalize import normalize_text
from backend.audioreader.llm.client import StringListCompletion
from backend.audioreader.llm.errors import LlmError
from backend.audioreader.llm.formula_speaker import (
    MAXIMUM_FORMULAS_PER_CALL,
    build_messages,
)

_CHARACTERS_PER_TOKEN = 4


@dataclass(frozen=True)
class CaseBatch:
    index: int
    source: str
    cases: list[EvalCase]

    @property
    def previous_paragraphs(self) -> list[str]:
        return self.cases[0].previous_paragraphs


@dataclass(frozen=True)
class CallRecord:
    batch_index: int
    source: str
    case_count: int
    is_valid: bool
    latency_seconds: float | None
    attempt_count: int | None
    error: str | None
    approximate_prompt_tokens: int


@dataclass(frozen=True)
class CaseResult:
    case: EvalCase
    batch_index: int
    got: str | None
    llm_score: TextScore | None
    baseline: str
    baseline_score: TextScore


_SpeakBatch = Callable[[CaseBatch], StringListCompletion]


def plan_batches(
    cases: list[EvalCase], batch_size: int = MAXIMUM_FORMULAS_PER_CALL
) -> list[CaseBatch]:
    """Consecutive cases of one source, at most ``batch_size`` per call; deterministic."""
    batches: list[CaseBatch] = []
    for case in cases:
        last_batch = batches[-1] if batches else None
        is_open = (
            last_batch is not None
            and last_batch.source == case.source
            and len(last_batch.cases) < batch_size
        )
        if is_open:
            last_batch.cases.append(case)
        else:
            batches.append(CaseBatch(len(batches), case.source, [case]))
    return batches


def estimate_prompt_tokens(batch: CaseBatch) -> int:
    messages = build_messages(
        batch.previous_paragraphs, [case.formula for case in batch.cases]
    )
    character_count = sum(len(message["content"]) for message in messages)
    return character_count // _CHARACTERS_PER_TOKEN


def speak_with_baseline(formula: str) -> str:
    """The production rule-based speaker followed by the deterministic normalizer."""
    try:
        return normalize_text(speak_latex(formula))
    except Exception:  # noqa: BLE001 - the stub parser asserts on some inputs; count as empty
        return ""


def _call_batch(
    speak_batch: _SpeakBatch, batch: CaseBatch
) -> tuple[CallRecord, list[str] | None]:
    prompt_tokens = estimate_prompt_tokens(batch)
    try:
        completion = speak_batch(batch)
    except LlmError as error:
        record = CallRecord(
            batch.index,
            batch.source,
            len(batch.cases),
            False,
            None,
            None,
            f"{type(error).__name__}: {error}",
            prompt_tokens,
        )
        return record, None
    record = CallRecord(
        batch.index,
        batch.source,
        len(batch.cases),
        True,
        completion.latency_seconds,
        completion.attempt_count,
        None,
        prompt_tokens,
    )
    return record, completion.items


def _build_results(batch: CaseBatch, spoken: list[str] | None) -> list[CaseResult]:
    results = []
    for position, case in enumerate(batch.cases):
        got = spoken[position] if spoken is not None else None
        baseline = speak_with_baseline(case.formula)
        results.append(
            CaseResult(
                case=case,
                batch_index=batch.index,
                got=got,
                llm_score=None if got is None else score_text(case.expected, got),
                baseline=baseline,
                baseline_score=score_text(case.expected, baseline),
            )
        )
    return results


def _run_batch(
    speak_batch: _SpeakBatch, batch: CaseBatch
) -> tuple[CallRecord, list[CaseResult]]:
    record, spoken = _call_batch(speak_batch, batch)
    return record, _build_results(batch, spoken)


def run_batches(
    batches: list[CaseBatch], speak_batch: _SpeakBatch, concurrency: int
) -> tuple[list[CallRecord], list[CaseResult]]:
    """Runs the batches on a small thread pool; output order follows batch order."""
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as executor:
        outcomes = list(executor.map(partial(_run_batch, speak_batch), batches))
    records = [record for record, _ in outcomes]
    results = [result for _, batch_results in outcomes for result in batch_results]
    return records, results


def percentile(sorted_values: list[float], fraction: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    rank = max(1, math.ceil(fraction * len(sorted_values)))
    return sorted_values[rank - 1]


def latency_summary(records: list[CallRecord]) -> dict[str, float | None]:
    latencies = sorted(
        record.latency_seconds
        for record in records
        if record.latency_seconds is not None
    )
    if not latencies:
        return {"min": None, "median": None, "p95": None, "max": None, "total": None}
    return {
        "min": latencies[0],
        "median": statistics.median(latencies),
        "p95": percentile(latencies, 0.95),
        "max": latencies[-1],
        "total": sum(latencies),
    }


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _rate(flags: list[bool]) -> float:
    return _mean([1.0 if flag else 0.0 for flag in flags])


def _llm_scores(results: list[CaseResult]) -> list[TextScore | None]:
    return [result.llm_score for result in results]


def metrics_for(results: list[CaseResult]) -> dict[str, float | int]:
    """Failed calls count as misses: they stay in the denominator with zero scores."""
    llm_scores = _llm_scores(results)
    baseline_scores = [result.baseline_score for result in results]
    return {
        "case_count": len(results),
        "llm_exact_match": _rate([s is not None and s.exact_match for s in llm_scores]),
        "llm_normalized_match": _rate(
            [s is not None and s.normalized_match for s in llm_scores]
        ),
        "llm_rule_score": _mean([s.rule_score if s else 0.0 for s in llm_scores]),
        "llm_key_token_recall": _mean(
            [s.key_token_recall if s else 0.0 for s in llm_scores]
        ),
        "llm_markup_rate": _rate([s is not None and s.has_markup for s in llm_scores]),
        "llm_digit_rate": _rate([s is not None and s.has_digits for s in llm_scores]),
        "llm_commentary_rate": _rate(
            [s is not None and s.has_commentary for s in llm_scores]
        ),
        "llm_length_insane_rate": _rate(
            [s is not None and not s.is_length_sane for s in llm_scores]
        ),
        "baseline_exact_match": _rate([s.exact_match for s in baseline_scores]),
        "baseline_normalized_match": _rate(
            [s.normalized_match for s in baseline_scores]
        ),
        "baseline_rule_score": _mean([s.rule_score for s in baseline_scores]),
    }


def metrics_by_category(results: list[CaseResult]) -> dict[str, dict[str, float | int]]:
    categories = sorted({result.case.category for result in results})
    return {
        category: metrics_for(
            [result for result in results if result.case.category == category]
        )
        for category in categories
    }


def _failure_sort_key(result: CaseResult) -> tuple[float, float]:
    score = result.llm_score
    if score is None:
        return (-1.0, -1.0)
    return (float(score.normalized_match), score.rule_score)


def rank_failures(results: list[CaseResult], count: int) -> list[CaseResult]:
    """Worst first: failed calls, then lowest rule score among non-matching cases."""
    failures = [
        result
        for result in results
        if result.llm_score is None or not result.llm_score.normalized_match
    ]
    return sorted(failures, key=_failure_sort_key)[:count]
