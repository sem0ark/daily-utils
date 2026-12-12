import sys
from collections.abc import Callable
from pathlib import Path

from backend.audioreader.settings import Settings
from backend.tests.audioreader.test_api import (
    PDF,
    status_of,
    upload,
    wait_status,
)
from backend.tests.audioreader.test_api_support import (
    create_app,
    make_ready_document,
    wait_until,
)
from fastapi.testclient import TestClient


def inline_worker(code: str) -> Callable[[Path, str | None], list[str]]:
    return lambda directory, pages=None: [sys.executable, "-c", code, str(directory)]


def client_with(tmp_path: Path, command) -> TestClient:
    settings = Settings(data_dir=tmp_path / "data", tts_provider="fake")
    return TestClient(create_app(settings, command))


def test_garbage_output_then_clean_exit_fails_without_result(tmp_path: Path) -> None:
    code = 'print(\'not json\'); print(\'[1,2]\'); print(\'{"type":"progress","stage":"bogus","progress":"x"}\')'
    with client_with(tmp_path, inline_worker(code)) as client:
        job_id = upload(client).json()["job_id"]
        job = wait_status(client, job_id, "failed")
    assert job["error"] == "worker finished without result"
    assert job["progress"] == 0


def test_unstartable_worker_fails_with_message(tmp_path: Path) -> None:
    with client_with(
        tmp_path, lambda d, pages=None: [str(tmp_path / "does-not-exist")]
    ) as client:
        job_id = upload(client).json()["job_id"]
        job = wait_status(client, job_id, "failed")
    assert job["error"].startswith("cannot start worker")


def test_done_without_manifest_is_invalid_manifest(tmp_path: Path) -> None:
    code = 'print(\'{"type":"done","page_count":1}\')'
    with client_with(tmp_path, inline_worker(code)) as client:
        job_id = upload(client).json()["job_id"]
        job = wait_status(client, job_id, "failed")
    assert job["error"].startswith("invalid manifest")


def test_done_with_nonzero_exit_fails(tmp_path: Path) -> None:
    code = 'import sys; print(\'{"type":"done","page_count":1}\'); sys.exit(2)'
    with client_with(tmp_path, inline_worker(code)) as client:
        job_id = upload(client).json()["job_id"]
        job = wait_status(client, job_id, "failed")
    assert job["error"] == "worker exited with code 2"


def test_cancelling_a_failed_job_removes_it_and_unknown_is_404(tmp_path: Path) -> None:
    with client_with(tmp_path, inline_worker("import sys; sys.exit(1)")) as client:
        job_id = upload(client).json()["job_id"]
        wait_status(client, job_id, "failed")
        assert client.delete(f"/v1/jobs/{job_id}").status_code == 204
        assert client.get(f"/v1/jobs/{job_id}").status_code == 404
        unknown = "/v1/jobs/00000000-0000-0000-0000-000000000000"
        assert client.delete(unknown).status_code == 404


def test_cancelled_job_leaves_no_part(tmp_path: Path) -> None:
    code = (
        "import time;"
        'print(\'{"type":"progress","stage":"ocr","progress":0.1}\',flush=True);'
        "time.sleep(60)"
    )
    with client_with(tmp_path, inline_worker(code)) as client:
        job_id = upload(client).json()["job_id"]
        assert wait_until(lambda: status_of(client, job_id)["progress"] > 0)
        client.delete(f"/v1/jobs/{job_id}")
        assert wait_until(lambda: status_of(client, job_id)["status"] == "cancelled")
        parts = tmp_path / "data" / "documents" / job_id / "parts"
        assert not list(parts.glob("*/manifest.json"))


def test_result_conflicts_until_completed(tmp_path: Path) -> None:
    with client_with(tmp_path, inline_worker("import time; time.sleep(60)")) as client:
        job_id = upload(client).json()["job_id"]
        url = f"/v1/jobs/{job_id}/result/manifest.json"
        assert client.get(url).status_code == 409
        client.delete(f"/v1/jobs/{job_id}")


def test_upload_rejects_empty_and_wrong_type(tmp_path: Path) -> None:
    with client_with(tmp_path, inline_worker("pass")) as client:
        assert upload(client, data=b"").status_code in (400, 415, 422)
        assert upload(
            client, name="a.txt", data=b"hello", ctype="text/plain"
        ).status_code in (400, 415, 422)
        assert PDF  # sanity


def test_unknown_processor_and_missing_file_are_rejected(tmp_path: Path) -> None:
    with client_with(tmp_path, inline_worker("pass")) as client:
        unknown = client.post(
            "/v1/jobs",
            files={"file": ("a.pdf", PDF, "application/pdf")},
            data={"processor": "nope"},
        )
        missing = client.post("/v1/jobs", data={"processor": "audioreader"})
        assert (unknown.status_code, missing.status_code) == (400, 422)
        assert client.post("/v1/jobs", json={"params": {}}).status_code == 422
        assert make_ready_document  # imported for the tts tests
