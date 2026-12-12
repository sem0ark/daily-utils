import json
from dataclasses import dataclass
from pathlib import Path

CASES_DIRECTORY = Path(__file__).resolve().parent / "cases"
_LOCAL_DIRECTORY_NAME = "local"
_REQUIRED_KEYS = ("id", "source", "category", "input", "expected")


@dataclass(frozen=True)
class EvalCase:
    identifier: str
    source: str
    category: str
    tags: list[str]
    formula: str
    expected: str
    previous_paragraphs: list[str]


def parse_case(raw_case: dict) -> EvalCase:
    missing_keys = [key for key in _REQUIRED_KEYS if key not in raw_case]
    if missing_keys:
        raise ValueError(f"case {raw_case.get('id', '?')} lacks keys {missing_keys}")
    return EvalCase(
        identifier=raw_case["id"],
        source=raw_case["source"],
        category=raw_case["category"],
        tags=list(raw_case.get("tags", [])),
        formula=raw_case["input"],
        expected=raw_case["expected"],
        previous_paragraphs=list(raw_case.get("previous_paragraphs", [])),
    )


def load_case_file(path: Path) -> list[EvalCase]:
    raw_cases = json.loads(path.read_text(encoding="utf-8"))
    return [parse_case(raw_case) for raw_case in raw_cases]


def discover_case_paths(cases_directory: Path = CASES_DIRECTORY) -> list[Path]:
    """Committed cases first, then the git-ignored local ones; each group sorted by name."""
    committed_paths = sorted(cases_directory.glob("*.json"))
    local_paths = sorted((cases_directory / _LOCAL_DIRECTORY_NAME).glob("*.json"))
    return [*committed_paths, *local_paths]


def find_duplicate_identifiers(cases: list[EvalCase]) -> list[str]:
    seen: set[str] = set()
    duplicates: list[str] = []
    for case in cases:
        if case.identifier in seen:
            duplicates.append(case.identifier)
        seen.add(case.identifier)
    return duplicates


def load_cases(paths: list[Path]) -> list[EvalCase]:
    cases = [case for path in paths for case in load_case_file(path)]
    duplicates = find_duplicate_identifiers(cases)
    if duplicates:
        raise ValueError(f"duplicate case ids: {duplicates}")
    return cases
