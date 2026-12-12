import hashlib
from collections import defaultdict

from backend.audioreader.eval.cases import EvalCase

_HOLDOUT_FRACTION = 0.3
SPLIT_NAMES = ("tune", "holdout", "all")
_MINIMUM_CATEGORY_SIZE_FOR_HOLDOUT = 2


def _stable_hash(identifier: str) -> str:
    return hashlib.sha256(identifier.encode("utf-8")).hexdigest()


def _holdout_count(category_size: int) -> int:
    if category_size < _MINIMUM_CATEGORY_SIZE_FOR_HOLDOUT:
        return 0
    return max(1, round(category_size * _HOLDOUT_FRACTION))


def holdout_identifiers(cases: list[EvalCase]) -> set[str]:
    """Per category, the cases with the smallest id hashes: a stratified, stable sample.

    The hash depends only on the id, so reordering the case files changes nothing;
    adding a case to a category can move at most the boundary case.
    """
    identifiers_by_category: dict[str, list[str]] = defaultdict(list)
    for case in cases:
        identifiers_by_category[case.category].append(case.identifier)
    holdout: set[str] = set()
    for identifiers in identifiers_by_category.values():
        ranked = sorted(identifiers, key=_stable_hash)
        holdout.update(ranked[: _holdout_count(len(identifiers))])
    return holdout


def select_split(cases: list[EvalCase], split_name: str) -> list[EvalCase]:
    if split_name == "all":
        return cases
    holdout = holdout_identifiers(cases)
    is_holdout_wanted = split_name == "holdout"
    return [case for case in cases if (case.identifier in holdout) == is_holdout_wanted]
