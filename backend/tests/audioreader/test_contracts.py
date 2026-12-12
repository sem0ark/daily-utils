import json
from pathlib import Path

from backend.audioreader import contracts as c

FIXTURES = Path(__file__).resolve().parent / "contract_fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_manifest_fixture() -> None:
    manifest = c.Manifest.model_validate(load_fixture("manifest.json"))
    for element in (e for p in manifest.pages for e in p.elements):
        assert all(0 <= v <= c.COORD_MAX for v in element.bbox)
        if element.words:
            assert len(element.spoken_text.split()) == len(element.words)


def test_tts_request_fixture() -> None:
    body = load_fixture("tts_request.json")
    request = c.TtsRequestCreate.model_validate(body["params"])
    assert body["processor"] == "audioreader-tts"
    assert request.start_element_id in {element.id for element in request.elements}


def test_tts_status_fixture_spans_are_element_relative() -> None:
    status = load_fixture("tts_status.json")
    ready = [part for part in status["parts"] if part.get("spans")]
    assert ready and all(
        c.Span.model_validate(span).start_sample
        < span["end_sample"]
        <= part["duration_samples"]
        for part in ready
        for span in part["spans"]
    )
    assert {part["status"] for part in status["parts"]} <= {s.value for s in c.TtsState}


def test_ingest_status_fixture_names_the_manifest_files() -> None:
    status = load_fixture("ingest_status.json")
    assert status["processor"] == "audioreader"
    assert {"manifest.json", "source.pdf"} <= set(status["result_files"])
    assert status["meta"]["stage"] is None or c.IngestStage(status["meta"]["stage"])
