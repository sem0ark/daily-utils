import io
import struct
import time
import wave
from pathlib import Path

import pytest
from backend.audioreader.contracts import Manifest
from backend.audioreader.settings import Settings
from backend.audioreader.tts.fake import FakeProvider
from backend.tests.audioreader.test_api_support import (
    FIXTURE_MANIFEST,
    create_app,
    make_ready_document,
    worker_command_for,
)
from fastapi.testclient import TestClient


class _FailingProvider(FakeProvider):
    async def synthesize(self, segments, voice, speed):
        raise RuntimeError("model crashed")
        yield


def _manifest_elements() -> list[dict]:
    manifest = Manifest.model_validate_json(FIXTURE_MANIFEST.read_text())
    return [
        {
            "id": element.id,
            "type": element.type.value,
            "spoken_text": element.spoken_text,
        }
        for page in manifest.pages
        for element in page.elements
    ]


def _build_body(document_id: str, **overrides) -> dict:
    elements = _manifest_elements()
    return {
        "document_id": document_id,
        "voice": "fake_a",
        "speed": 1.0,
        "start_element_id": elements[0]["id"],
        "lookahead": 3,
        "elements": elements,
        **overrides,
    }


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", tts_provider="fake")


@pytest.fixture
def client(settings: Settings):
    with TestClient(create_app(settings, tts_provider=FakeProvider())) as test_client:
        yield test_client


@pytest.fixture
def document_id(settings: Settings) -> str:
    return make_ready_document(settings)


TTS = "audioreader-tts"


def _status(client: TestClient, job_id: str) -> dict:
    return client.get(f"/v1/jobs/{job_id}").json()


def _poll_until(client: TestClient, job_id: str, wanted: str) -> dict:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status = _status(client, job_id)
        if status["status"] == wanted:
            return status
        time.sleep(0.01)
    raise AssertionError(f"job never became {wanted}")


def _post(client: TestClient, document_id: str, **overrides):
    return client.post(
        "/v1/jobs",
        json={"processor": TTS, "params": _build_body(document_id, **overrides)},
    )


def _create(client: TestClient, document_id: str, **overrides) -> dict:
    response = _post(client, document_id, **overrides)
    assert response.status_code == 202
    return response.json()


def _part(status: dict, index: int = 0) -> dict:
    return status["parts"][index]


def _audio(job_id: str, element_id: str = "p0001_e001") -> str:
    return f"/v1/jobs/{job_id}/result/{element_id}.wav"


def test_create_returns_job_with_a_part_per_element(client, document_id):
    created = _create(client, document_id)
    assert created["processor"] == TTS
    assert [part["id"] for part in created["parts"]] == [
        element["id"] for element in _manifest_elements()
    ]
    assert created["meta"]["voice"] == "fake_a"


def test_poll_reaches_completed_with_durations_and_relative_spans(client, document_id):
    created = _create(client, document_id)
    status = _poll_until(client, created["job_id"], "completed")
    first = _part(status)
    assert first["duration_samples"] > 0 and first["spans"][0]["start_sample"] == 0


def test_audio_is_a_valid_non_silent_wav(client, document_id):
    created = _create(client, document_id)
    _poll_until(client, created["job_id"], "completed")
    response = client.get(_audio(created["job_id"]))
    with wave.open(io.BytesIO(response.content)) as reader:
        frames = reader.readframes(reader.getnframes())
    samples = struct.unpack(f"<{len(frames) // 2}h", frames)
    assert response.headers["content-type"] == "audio/wav"
    assert max(samples) > 1000


def test_audio_supports_range_requests(client, document_id):
    created = _create(client, document_id)
    _poll_until(client, created["job_id"], "completed")
    response = client.get(_audio(created["job_id"]), headers={"Range": "bytes=0-99"})
    assert (
        response.status_code,
        len(response.content),
        response.headers["accept-ranges"],
    ) == (206, 100, "bytes")


def test_audio_of_unfinished_element_conflicts(client, document_id):
    created = _create(client, document_id, lookahead=1)
    assert client.get(_audio(created["job_id"], "p0001_e015")).status_code == 409


def test_unknown_audio_file_is_404(client, document_id):
    created = _create(client, document_id)
    job_id = created["job_id"]
    assert client.get(_audio(job_id, "el_nope")).status_code == 404
    assert client.get(f"/v1/jobs/{job_id}/result/p0001_e001.mp3").status_code == 404


def test_patch_moves_focus_and_returns_status(client, document_id):
    created = _create(client, document_id)
    response = client.patch(
        f"/v1/jobs/{created['job_id']}",
        json={"params": {"focus_element_id": "p0001_e015", "lookahead": 1}},
    )
    assert (response.status_code, response.json()["meta"]["focus_element_id"]) == (
        200,
        "p0001_e015",
    )


def test_patch_back_to_finished_paragraph_is_ready_in_the_response(client, document_id):
    created = _create(client, document_id)
    _poll_until(client, created["job_id"], "completed")
    response = client.patch(
        f"/v1/jobs/{created['job_id']}",
        json={"params": {"focus_element_id": "p0001_e001"}},
    )
    assert _part(response.json())["status"] == "ready"


def test_patch_rejects_unknown_element_and_bad_params(client, document_id):
    job_id = _create(client, document_id)["job_id"]
    unknown = client.patch(
        f"/v1/jobs/{job_id}", json={"params": {"focus_element_id": "x"}}
    )
    invalid = client.patch(f"/v1/jobs/{job_id}", json={"params": {"lookahead": 0}})
    assert (unknown.status_code, invalid.status_code) == (404, 422)


def test_same_text_in_new_job_is_instantly_completed(client, document_id):
    first = _create(client, document_id)
    _poll_until(client, first["job_id"], "completed")
    assert _create(client, document_id)["status"] == "completed"


def test_delete_ends_the_session(client, document_id):
    created = _create(client, document_id)
    job_id = created["job_id"]
    assert client.delete(f"/v1/jobs/{job_id}").status_code == 204
    assert client.get(f"/v1/jobs/{job_id}").status_code == 404
    assert client.get("/v1/jobs?processor=audioreader-tts").json() == []


def test_deleting_the_document_ends_its_sessions(settings, tmp_path):
    app = create_app(settings, worker_command_for(tmp_path, "ok"))
    with TestClient(app) as client:
        document = client.post(
            "/v1/jobs",
            files={"file": ("a.pdf", b"%PDF-1.4 fake", "application/pdf")},
            data={"processor": "audioreader"},
        ).json()["job_id"]
        _poll_until(client, document, "completed")
        session = _create(client, document)["job_id"]
        assert client.delete(f"/v1/jobs/{document}").status_code == 204
        patch = client.patch(
            f"/v1/jobs/{session}", json={"params": {"focus_element_id": "p0001_e001"}}
        )
        assert patch.status_code == 404


def test_unknown_document_is_404(client):
    response = _post(client, "00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


def test_unready_document_conflicts(client, settings):
    processing = make_ready_document(settings, ready=False)
    assert _post(client, processing).status_code == 409


@pytest.mark.parametrize(
    ("overrides", "status_code"),
    [
        ({"voice": "nope"}, 422),
        ({"speed": 9.0}, 422),
        ({"elements": []}, 422),
        ({"lookahead": 0}, 422),
        ({"start_element_id": "el_nope"}, 404),
    ],
)
def test_invalid_bodies(client, document_id, overrides, status_code):
    assert _post(client, document_id, **overrides).status_code == status_code


def test_duplicate_element_ids_are_422(client, document_id):
    elements = _manifest_elements()
    response = _post(client, document_id, elements=[elements[0], elements[0]])
    assert response.status_code == 422


def test_unknown_job_routes_are_404(client):
    unknown = "/v1/jobs/00000000-0000-0000-0000-000000000000"
    codes = [
        client.get(unknown).status_code,
        client.patch(unknown, json={"params": {}}).status_code,
        client.delete(unknown).status_code,
        client.get(f"{unknown}/result/a.wav").status_code,
    ]
    assert codes == [404, 404, 404, 404]


def test_processors_without_mutable_params_reject_patch(settings, tmp_path):
    with TestClient(
        create_app(settings, worker_command_for(tmp_path, "hang"))
    ) as client:
        job = client.post(
            "/v1/jobs",
            files={"file": ("a.pdf", b"%PDF-1.4 fake", "application/pdf")},
            data={"processor": "audioreader"},
        ).json()
        response = client.patch(f"/v1/jobs/{job['job_id']}", json={"params": {}})
        client.delete(f"/v1/jobs/{job['job_id']}")
    assert response.status_code == 405


def test_unavailable_provider_is_503(settings, document_id, monkeypatch):
    monkeypatch.setattr(
        "backend.audioreader.context.provider_available", lambda name: False
    )
    with TestClient(create_app(settings)) as unavailable:
        assert _post(unavailable, document_id).status_code == 503


def test_failed_paragraph_is_reported_over_http(settings, document_id):
    with TestClient(create_app(settings, tts_provider=_FailingProvider())) as failing:
        created = _create(failing, document_id)
        status = _poll_until(failing, created["job_id"], "failed")
    assert _part(status)["error"] == "model crashed"
