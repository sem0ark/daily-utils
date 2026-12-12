import json
from functools import cache
from pathlib import Path
from typing import Any

DATA_DIRECTORY = Path(__file__).parent / "data"


@cache
def load_table(name: str) -> dict[str, Any]:
    """Speech configuration lives in JSON so vocabularies can grow without touching code."""
    return json.loads((DATA_DIRECTORY / f"{name}.json").read_text(encoding="utf-8"))
