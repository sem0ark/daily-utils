import json
import re
from pathlib import Path

import pytest
from backend.audioreader.eval.cases import (
    CASES_DIRECTORY,
    discover_case_paths,
    find_duplicate_identifiers,
    load_case_file,
    load_cases,
    parse_case,
)

RAW_CASE = {
    "id": "a-1",
    "source": "synthetic",
    "category": "equation",
    "input": "x^2",
    "expected": "x squared",
}


def test_parse_case_maps_fields_and_defaults() -> None:
    case = parse_case(RAW_CASE)

    assert case.identifier == "a-1"
    assert case.formula == "x^2"
    assert case.tags == []
    assert case.previous_paragraphs == []


@pytest.mark.parametrize(
    "missing_key", ["id", "source", "category", "input", "expected"]
)
def test_parse_case_rejects_missing_keys(missing_key: str) -> None:
    raw_case = {key: value for key, value in RAW_CASE.items() if key != missing_key}

    with pytest.raises(ValueError, match="lacks keys"):
        parse_case(raw_case)


def test_load_case_file_reads_json_list(tmp_path: Path) -> None:
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([RAW_CASE]), encoding="utf-8")

    cases = load_case_file(path)

    assert [case.identifier for case in cases] == ["a-1"]


def test_load_cases_rejects_duplicate_identifiers(tmp_path: Path) -> None:
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([RAW_CASE, RAW_CASE]), encoding="utf-8")

    with pytest.raises(ValueError, match="duplicate"):
        load_cases([path])


def test_find_duplicate_identifiers_reports_repeats() -> None:
    first = parse_case(RAW_CASE)

    assert find_duplicate_identifiers([first, first]) == ["a-1"]


def test_discover_case_paths_puts_local_cases_last(tmp_path: Path) -> None:
    (tmp_path / "local").mkdir()
    (tmp_path / "b.json").write_text("[]")
    (tmp_path / "a.json").write_text("[]")
    (tmp_path / "local" / "c.json").write_text("[]")

    paths = discover_case_paths(tmp_path)

    assert [path.name for path in paths] == ["a.json", "b.json", "c.json"]


def test_committed_cases_are_valid_and_unique() -> None:
    cases = load_cases(sorted(CASES_DIRECTORY.glob("*.json")))

    assert len(cases) >= 60
    assert all(case.category for case in cases)


def test_committed_expected_text_has_no_digits_or_markup() -> None:
    cases = load_cases(sorted(CASES_DIRECTORY.glob("*.json")))

    offending = [
        case.identifier
        for case in cases
        if any(
            character.isdigit() or character in "\\^_{}$" for character in case.expected
        )
    ]
    assert offending == []


MIXED_CASE_ELEMENT_TOKEN_RE = re.compile(
    r"\b(?:He|Li|Be|Ne|Na|Mg|Al|Si|Cl|Ar|Ca|Sc|Ti|Cr|Mn|Fe|Co|Ni|Cu|Zn|Ga|Ge|As|Se|Br|Kr|Rb|Sr|Zr|Nb|Mo|Tc|Ru|Rh|Pd|Ag|Cd|In|Sn|Sb|Te|Xe|Cs|Ba|La|Ce|Pr|Nd|Pm|Sm|Eu|Gd|Tb|Dy|Ho|Er|Tm|Yb|Lu|Hf|Ta|Re|Os|Ir|Pt|Au|Hg|Tl|Pb|Bi|Po|At|Rn|Fr|Ra|Ac|Th|Pa|Np|Pu|Am|Cm|Bk|Cf|Es|Fm|Md|No|Lr)\b"
)
FORMULA_REMNANT_RE = re.compile(r"\b[A-Z][a-z]?\d")
CAPITAL_RUN_RE = re.compile(r"\b(?:[A-Z]\s+){2,}[A-Z]\b")


def test_all_expected_text_uses_spoken_chemistry_conventions() -> None:
    cases = load_cases(discover_case_paths())

    offending = [
        case.identifier
        for case in cases
        if (
            MIXED_CASE_ELEMENT_TOKEN_RE.search(case.expected)
            or FORMULA_REMNANT_RE.search(case.expected)
            or ("dash" in case.expected.lower() and case.category != "code")
            or any(character.isdigit() for character in case.expected)
            or (
                case.category != "code"
                and CAPITAL_RUN_RE.search(case.expected)
                and "B P V" not in case.expected
                and "V zero" not in case.expected
            )
        )
    ]

    assert offending == []


def test_expected_text_uses_mole_percent_only_for_stated_chemical_units() -> None:
    cases = load_cases(discover_case_paths())

    offending = [
        case.identifier
        for case in cases
        if case.category == "chemical"
        and "mole percent" in case.expected
        and not re.search(r"mol\s*%", case.formula)
    ]

    assert offending == []


@pytest.mark.parametrize(
    ("identifier", "spoken"),
    [
        (
            "synthetic-decomposition",
            "calcium carbonate yields calcium oxide plus carbon dioxide",
        ),
    ],
)
def test_named_chemical_cases_use_compound_names(identifier: str, spoken: str) -> None:
    cases = {case.identifier: case for case in load_cases(discover_case_paths())}

    assert spoken in cases[identifier].expected


def test_expected_text_uses_one_ellipsis_convention() -> None:
    cases = load_cases(discover_case_paths())

    assert all("ellipsis" not in case.expected.lower() for case in cases)
