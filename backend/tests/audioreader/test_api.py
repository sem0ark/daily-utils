import sys
import time
from pathlib import Path

import pymupdf
import pytest
from backend.audioreader.contracts import Manifest
from backend.audioreader.settings import Settings
from backend.files.encrypted_pdf import encrypt_pdf
from backend.tests.audioreader.test_api_support import (
    create_app,
    wait_until,
    worker_command_for,
)
from fastapi.testclient import TestClient

PDF = b"%PDF-1.4\n%fake\n" + b"0" * 1000
INGEST = {"processor": "audioreader"}


def make_client(
    tmp_path: Path, mode: str = "ok", kill_after: float = 5.0, **overrides: object
) -> TestClient:
    settings = Settings(
        data_dir=tmp_path / "data",
        **{"tts_provider": "fake", **overrides},
    )
    return TestClient(
        create_app(settings, worker_command_for(tmp_path, mode), kill_after=kill_after)
    )


def upload(
    client: TestClient,
    name: str = "paper.pdf",
    data: bytes = PDF,
    ctype: str = "application/pdf",
    **form: str,
):
    return client.post(
        "/v1/jobs", files={"file": (name, data, ctype)}, data={**INGEST, **form}
    )


def status_of(client: TestClient, job_id: str) -> dict:
    return client.get(f"/v1/jobs/{job_id}").json()


def wait_status(client: TestClient, job_id: str, status: str) -> dict:
    assert wait_until(lambda: status_of(client, job_id)["status"] == status), status_of(
        client, job_id
    )
    return status_of(client, job_id)


def stage_of(client: TestClient, job_id: str) -> str | None:
    return status_of(client, job_id)["meta"]["stage"]


def job_ids(client: TestClient) -> list[str]:
    return [
        job["job_id"] for job in client.get("/v1/jobs?processor=audioreader").json()
    ]


def test_health_reports_capabilities_of_both_processors(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        health = client.get("/health").json()
    assert health["processors"] == ["audioreader", "audioreader-tts"]
    assert health["details"]["audioreader"] == {"ingest": True, "formulas": False}
    voices = health["details"]["audioreader-tts"]["voices"]
    assert [voice["id"] for voice in voices] == ["fake_a", "fake_b"]


def test_health_formulas_configured(tmp_path: Path) -> None:
    with make_client(
        tmp_path, azure_endpoint="https://x", azure_api_key="k", azure_deployment="d"
    ) as client:
        assert client.get("/health").json()["details"]["audioreader"]["formulas"]


def test_settings_from_env_azure_missing_never_crashes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_DEPLOYMENT",
        "AI_API_URL",
        "AI_API_KEY",
        "AI_MODEL_NAME",
    ):
        monkeypatch.delenv(name, raising=False)
    assert Settings.from_env().formulas_configured is False
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://e")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "k")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "d")
    assert Settings.from_env().formulas_configured is True
    for name in (
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_DEPLOYMENT",
    ):
        monkeypatch.delenv(name)
    monkeypatch.setenv("AI_API_URL", "https://proxy")
    monkeypatch.setenv("AI_API_KEY", "k")
    assert Settings.from_env().formulas_configured is True


def test_tts_unavailable_when_provider_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "backend.audioreader.context.provider_available", lambda name: False
    )
    with make_client(tmp_path) as client:
        details = client.get("/health").json()["details"]["audioreader-tts"]
    assert details == {"available": False, "voices": []}


def test_upload_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("backend.api.MAX_FILE_SIZE", 2000)
    with make_client(tmp_path) as client:
        assert upload(client, "a.txt", b"hello", "text/plain").status_code == 415
        assert (
            upload(client, "a.pdf", b"not a pdf", "application/pdf").status_code == 415
        )
        assert upload(client, "big.pdf", b"%PDF-" + b"0" * 5000).status_code == 413
        assert job_ids(client) == []


def test_upload_to_ready(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        response = upload(client)
        assert response.status_code == 202
        job = response.json()
        assert job["processor"] == "audioreader" and job["meta"]["title"] == "paper"
        ready = wait_status(client, job["job_id"], "completed")
        assert ready["progress"] == 100 and ready["meta"]["page_count"] == 1
        assert ready["meta"]["stage"] is None
        assert ready["result_files"] == ["manifest.json", "source.pdf"]
        manifest = Manifest.model_validate(
            client.get(f"/v1/jobs/{job['job_id']}/result/manifest.json").json()
        )
        assert manifest.pages[0].elements
        assert job_ids(client) == [job["job_id"]]


def test_progress_is_monotonic(tmp_path: Path) -> None:
    with make_client(tmp_path, "hang") as client:
        job_id = upload(client).json()["job_id"]
        assert wait_until(lambda: status_of(client, job_id)["progress"] >= 20)
        assert stage_of(client, job_id) == "ocr"
        client.delete(f"/v1/jobs/{job_id}")


def test_failed_with_worker_error(tmp_path: Path) -> None:
    with make_client(tmp_path, "fail") as client:
        job_id = upload(client).json()["job_id"]
        assert wait_status(client, job_id, "failed")["error"] == "boom"
        assert client.get(f"/v1/jobs/{job_id}/result/manifest.json").status_code == 409


def test_failed_with_exit_code(tmp_path: Path) -> None:
    with make_client(tmp_path, "crash") as client:
        job_id = upload(client).json()["job_id"]
        error = wait_status(client, job_id, "failed")["error"]
    assert error == "worker exited with code 3"


def test_cancel_running_job(tmp_path: Path) -> None:
    with make_client(tmp_path, "hang") as client:
        job_id = upload(client).json()["job_id"]
        assert wait_until(lambda: status_of(client, job_id)["progress"] > 0)
        started = time.monotonic()
        assert client.delete(f"/v1/jobs/{job_id}").status_code == 204
        assert status_of(client, job_id)["status"] == "cancelled"
        assert time.monotonic() - started < 5
        assert client.get(f"/v1/jobs/{job_id}/result/manifest.json").status_code == 409


def test_cancel_escalates_to_sigkill(tmp_path: Path) -> None:
    with make_client(tmp_path, "stubborn", kill_after=0.5) as client:
        job_id = upload(client).json()["job_id"]
        assert wait_until(lambda: status_of(client, job_id)["progress"] > 0)
        assert client.delete(f"/v1/jobs/{job_id}").status_code == 204
        assert status_of(client, job_id)["status"] == "cancelled"


def test_queue_is_single_concurrency_and_queued_cancel(tmp_path: Path) -> None:
    with make_client(tmp_path, "hang") as client:
        first = upload(client).json()["job_id"]
        second = upload(client, "two.pdf").json()["job_id"]
        assert wait_until(lambda: status_of(client, first)["progress"] > 0)
        assert status_of(client, second)["status"] == "pending"
        assert stage_of(client, second) == "queued"
        client.delete(f"/v1/jobs/{second}")
        assert status_of(client, second)["status"] == "cancelled"
        client.delete(f"/v1/jobs/{first}")


def test_deleting_a_finished_job_removes_its_files(tmp_path: Path) -> None:
    with make_client(tmp_path, "ok") as client:
        job_id = upload(client).json()["job_id"]
        wait_status(client, job_id, "completed")
        directory = tmp_path / "data" / "documents" / job_id
        assert directory.exists()
        assert client.delete(f"/v1/jobs/{job_id}").status_code == 204
        assert client.get(f"/v1/jobs/{job_id}").status_code == 404
        assert not directory.exists()
        assert client.delete(f"/v1/jobs/{job_id}").status_code == 404


def test_cancelled_job_is_removed_by_a_second_delete(tmp_path: Path) -> None:
    with make_client(tmp_path, "hang") as client:
        job_id = upload(client).json()["job_id"]
        assert wait_until(lambda: status_of(client, job_id)["progress"] > 0)
        client.delete(f"/v1/jobs/{job_id}")
        assert status_of(client, job_id)["status"] == "cancelled"
        assert client.delete(f"/v1/jobs/{job_id}").status_code == 204
        assert client.get(f"/v1/jobs/{job_id}").status_code == 404
        assert not (tmp_path / "data" / "documents" / job_id).exists()


def test_unknown_ids_404(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        for path in ("", "/result/manifest.json", "/result"):
            assert (
                client.get(
                    f"/v1/jobs/00000000-0000-0000-0000-000000000000{path}"
                ).status_code
                == 404
            )


def test_source_file_supports_ranges_and_media_type(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job_id = upload(client).json()["job_id"]
        wait_status(client, job_id, "completed")
        url = f"/v1/jobs/{job_id}/result/source.pdf"
        full = client.get(url)
        assert full.status_code == 200 and full.content == PDF
        assert full.headers["content-type"] == "application/pdf"
        assert full.headers["content-disposition"].startswith("inline")
        part = client.get(url, headers={"Range": "bytes=0-4"})
        assert part.status_code == 206 and part.content == b"%PDF-"
        assert (
            "attachment"
            in client.get(url + "?download=true").headers["content-disposition"]
        )


def test_finished_documents_survive_a_restart(tmp_path: Path) -> None:
    with make_client(tmp_path, "ok") as client:
        job_id = upload(client).json()["job_id"]
        wait_status(client, job_id, "completed")
    with make_client(tmp_path, "ok") as client:
        restored = status_of(client, job_id)
        assert (
            restored["status"] == "completed" and restored["meta"]["title"] == "paper"
        )
        assert client.get(f"/v1/jobs/{job_id}/result/manifest.json").status_code == 200


def test_restart_marks_interrupted_jobs_failed(tmp_path: Path) -> None:
    with make_client(tmp_path, "hang") as client:
        job_id = upload(client).json()["job_id"]
        assert wait_until(lambda: status_of(client, job_id)["progress"] > 0)
        meta = tmp_path / "data" / "documents" / job_id / "jobs" / f"{job_id}.json"
    meta.write_text(meta.read_text().replace('"failed"', '"processing"'))
    with make_client(tmp_path, "ok") as client:
        job = status_of(client, job_id)
        assert job["status"] == "failed" and job["error"] == "interrupted"


def encrypted_pdf_bytes(password: str) -> bytes:
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Secret text")
    content = encrypt_pdf(document.tobytes(), password)
    document.close()
    return content


def test_encrypted_upload_stays_encrypted_on_disk(tmp_path: Path) -> None:
    content = encrypted_pdf_bytes("secret")
    with make_client(tmp_path) as client:
        response = upload(
            client,
            "paper.pdf.enc",
            content,
            "application/octet-stream",
            password="secret",
        )
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        assert response.json()["meta"]["title"] == "paper"
        assert response.json()["meta"]["encrypted"] is True
        wait_status(client, job_id, "completed")
        stored = tmp_path / "data" / "documents" / job_id / "source.pdf"
        assert stored.read_bytes() == content
        with pymupdf.open(stored) as document:
            assert document.needs_pass
        served = client.get(f"/v1/jobs/{job_id}/result/source.pdf")
        assert served.content == content
        assert b"Secret text" not in stored.read_bytes()


def test_password_reaches_the_worker_only_through_stdin(tmp_path: Path) -> None:
    code = (
        "import sys,json;"
        "first=sys.stdin.readline().rstrip();"
        "ok=first=='secret' and 'secret' not in ' '.join(sys.argv);"
        "print(json.dumps({'type':'error','message':'stdin-ok' if ok else 'stdin-bad'}),flush=True);"
        "sys.exit(1)"
    )
    settings = Settings(data_dir=tmp_path / "data", tts_provider="fake")
    app = create_app(
        settings, lambda d, pages=None: [sys.executable, "-c", code, str(d)]
    )
    with TestClient(app) as client:
        job_id = upload(
            client, "p.pdf.enc", encrypted_pdf_bytes("secret"), password="secret"
        ).json()["job_id"]
        assert wait_status(client, job_id, "failed")["error"] == "stdin-ok"


def test_intermediates_of_encrypted_documents_are_removed(tmp_path: Path) -> None:
    code = (
        "import sys,pathlib,json;"
        "d=pathlib.Path(sys.argv[1]);(d/'pages').mkdir();(d/'pages'/'1.png').write_bytes(b'x');"
        "(d/'ocr').mkdir();(d/'ocr'/'001.json').write_text('{}');"
        "print(json.dumps({'type':'done','page_count':1}),flush=True)"
    )
    settings = Settings(data_dir=tmp_path / "data", tts_provider="fake")
    app = create_app(
        settings, lambda d, pages=None: [sys.executable, "-c", code, str(d)]
    )
    with TestClient(app) as client:
        job_id = upload(
            client, "p.pdf.enc", encrypted_pdf_bytes("secret"), password="secret"
        ).json()["job_id"]
        wait_until(lambda: status_of(client, job_id)["status"] != "processing")
        directory = tmp_path / "data" / "documents" / job_id
        assert not (directory / "pages").exists()
        assert not (directory / "ocr").exists()


def test_encrypted_upload_requires_the_right_password(tmp_path: Path) -> None:
    content = encrypted_pdf_bytes("secret")
    with make_client(tmp_path) as client:
        missing = upload(client, "a.pdf.enc", content)
        wrong = upload(client, "a.pdf.enc", content, password="nope")
        assert (missing.status_code, wrong.status_code) == (400, 400)
        assert job_ids(client) == []


def test_private_form_fields_are_never_reported(tmp_path: Path) -> None:
    with make_client(tmp_path, "hang") as client:
        created = upload(
            client, "p.pdf.enc", encrypted_pdf_bytes("secret"), password="secret"
        ).json()
        listed = client.get("/v1/jobs?processor=audioreader").text
        assert "secret" not in str(created) + listed
        assert all(not key.startswith("_") for key in created["meta"])
        client.delete(f"/v1/jobs/{created['job_id']}")
