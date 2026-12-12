import pytest
from backend.audioreader.ingest.chemistry import (
    find_known_chemical_formulas,
    speak_chemical_token,
)
from backend.audioreader.ingest.config_data import load_table


@pytest.mark.parametrize(
    ("formula", "spoken"),
    [
        ("P2O5", "phosphorus pentoxide"),
        ("BaO", "barium oxide"),
        ("Ca(OH)2", "calcium hydroxide"),
        ("NaCl", "sodium chloride"),
    ],
)
def test_find_known_chemical_formulas_returns_name(formula: str, spoken: str) -> None:
    assert find_known_chemical_formulas(f"sample {formula}") == [(formula, spoken)]


def test_find_known_chemical_formulas_returns_longest_matches_first() -> None:
    assert find_known_chemical_formulas("Ca(PO3)2 and CaO") == [
        ("Ca(PO3)2", "calcium metaphosphate"),
        ("CaO", "calcium oxide"),
    ]


@pytest.mark.parametrize(
    ("token", "spoken"),
    [
        ("V2O5", "vanadium pentoxide"),
        ("V4+", "vanadium four plus"),
        ("Fe3+", "iron three plus"),
        ("Na+", "sodium plus"),
        ("O2-", "oxygen two minus"),
        ("PO4-", "phosphate"),
        ("TiO2", "titanium dioxide"),
        ("La2O3", "lanthanum oxide"),
        ("RuO2", "ruthenium dioxide"),
        ("Nb2O5", "niobium pentoxide"),
        ("SnO", "tin oxide"),
        ("Fe3Ni3CoCrAl", "iron three, nickel three, cobalt, chromium, aluminum"),
        (
            "40P2O5-25B2O3-35BaO",
            "forty phosphorus pentoxide, twenty-five boron trioxide, thirty-five barium oxide",
        ),
        (
            "66.7B2O3-0.3V2O5",
            "sixty-six point seven boron trioxide, zero point three vanadium pentoxide",
        ),
    ],
)
def test_speak_chemical_token_recognizes_chemistry(token: str, spoken: str) -> None:
    assert speak_chemical_token(token) == spoken


@pytest.mark.parametrize(
    "token",
    [
        "BPV9",
        "SCNB",
        "S53P4",
        "Hello",
        "NASA",
        "I-",
        "C+",
        "Scan",
        "Co",
        "Cat",
        "A-B",
        "2024-05",
        "Ni",
    ],
)
def test_speak_chemical_token_ignores_prose(token: str) -> None:
    assert speak_chemical_token(token) is None


@pytest.mark.parametrize("name", ["chemistry", "latex", "speech"])
def test_speech_tables_are_loaded_from_json(name: str) -> None:
    assert load_table(name)


@pytest.mark.parametrize("token", ["NBOs", "BO", "VO", "Ar-", "Ne-", "WO"])
def test_speak_chemical_token_ignores_glass_acronyms_and_hyphenated_words(
    token: str,
) -> None:
    assert speak_chemical_token(token) is None
