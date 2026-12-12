"""One document converted by several ingest jobs, one page range each."""

from pathlib import Path

import pymupdf
from backend.audioreader.contracts import Manifest
from backend.tests.audioreader.test_api import (
    job_ids,
    make_client,
    status_of,
    upload,
    wait_status,
)
from fastapi.testclient import TestClient


def pdf_bytes(pages: int = 25) -> bytes:
    document = pymupdf.open()
    for number in range(pages):
        document.new_page().insert_text((72, 72), f"Page {number}")
    content = document.tobytes()
    document.close()
    return content


def more(client: TestClient, document_id: str, pages: list[int], **params):
    return client.post(
        "/v1/jobs",
        json={
            "processor": "audioreader",
            "params": {"document_id": document_id, "pages": pages, **params},
        },
    )


def manifest_of(client: TestClient, job_id: str) -> Manifest:
    return Manifest.model_validate(
        client.get(f"/v1/jobs/{job_id}/result/manifest.json").json()
    )


def test_first_job_converts_only_its_range(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, data=pdf_bytes(), pages="0-12").json()
        assert job["meta"]["pages"] == [0, 12] and job["meta"]["page_count"] == 25
        assert job["meta"]["document_id"] == job["job_id"]
        done = wait_status(client, job["job_id"], "completed")
        assert done["meta"]["pages"] == [0, 12]
        manifest = manifest_of(client, job["job_id"])
        assert (manifest.first_page, manifest.end_page, manifest.page_count) == (
            0,
            12,
            25,
        )
        assert len(manifest.page_sizes) == 25


def test_ranges_are_cut_at_the_document_and_leave_no_short_tail(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        assert upload(client, data=pdf_bytes(), pages="0-20").json()["meta"][
            "pages"
        ] == [0, 25]
        assert upload(client, data=pdf_bytes(), pages="0-10").json()["meta"][
            "pages"
        ] == [0, 10]
        assert upload(client, data=pdf_bytes(8), pages="0-20").json()["meta"][
            "pages"
        ] == [0, 8]


def test_default_range_is_the_whole_document(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, data=pdf_bytes()).json()
        assert job["meta"]["pages"] == [0, 25]


def test_later_jobs_reuse_the_stored_pdf(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        first = upload(client, data=pdf_bytes(), pages="0-12").json()
        wait_status(client, first["job_id"], "completed")
        response = more(client, first["job_id"], [12, 25])
        assert response.status_code == 202
        second = response.json()
        assert second["job_id"] != first["job_id"]
        assert second["file_name"] == "paper.pdf"
        assert second["meta"]["document_id"] == first["job_id"]
        assert second["meta"]["title"] == "paper"
        wait_status(client, second["job_id"], "completed")
        assert (manifest_of(client, second["job_id"]).first_page) == 12
        assert set(job_ids(client)) == {first["job_id"], second["job_id"]}
        assert (
            client.get(f"/v1/jobs/{second['job_id']}/result/source.pdf").status_code
            == 200
        )


def test_later_job_validation(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        first = upload(client, data=pdf_bytes(), pages="0-12").json()["job_id"]
        unknown = "00000000-0000-0000-0000-000000000000"
        assert more(client, unknown, [0, 1]).status_code == 404
        assert more(client, "not-an-id", [0, 1]).status_code == 404
        assert more(client, first, [30, 40]).status_code == 400
        assert more(client, first, [3, 3]).status_code == 400
        assert more(client, first, "x").status_code == 422
        assert (
            client.post(
                "/v1/jobs",
                json={"processor": "audioreader", "params": {"document_id": first}},
            ).status_code
            == 422
        )
        assert len(job_ids(client)) == 1


def test_deleting_jobs_keeps_the_document_until_the_last_one(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        first = upload(client, data=pdf_bytes(), pages="0-12").json()["job_id"]
        wait_status(client, first, "completed")
        second = more(client, first, [12, 25]).json()["job_id"]
        wait_status(client, second, "completed")
        directory = tmp_path / "data" / "documents" / first
        assert client.delete(f"/v1/jobs/{second}").status_code == 204
        assert not (directory / "parts" / "00012-00025").exists()
        assert (directory / "source.pdf").is_file()
        assert manifest_of(client, first).end_page == 12
        assert client.delete(f"/v1/jobs/{first}").status_code == 204
        assert not directory.exists()


def test_jobs_survive_a_restart(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        first = upload(client, data=pdf_bytes(), pages="0-12").json()["job_id"]
        wait_status(client, first, "completed")
        second = more(client, first, [12, 25]).json()["job_id"]
        wait_status(client, second, "completed")
    with make_client(tmp_path) as client:
        for job_id, pages in ((first, [0, 12]), (second, [12, 25])):
            job = status_of(client, job_id)
            assert job["status"] == "completed" and job["meta"]["pages"] == pages
            assert job["meta"]["document_id"] == first
            assert manifest_of(client, job_id).first_page == pages[0]


def test_later_jobs_of_an_encrypted_document_need_the_password(tmp_path: Path) -> None:
    document = pymupdf.open()
    for _ in range(25):
        document.new_page()
    from backend.files.encrypted_pdf import encrypt_pdf

    content = encrypt_pdf(document.tobytes(), "secret")
    document.close()
    with make_client(tmp_path) as client:
        first = upload(
            client,
            "p.pdf.enc",
            content,
            "application/octet-stream",
            password="secret",
            pages="0-12",
        ).json()["job_id"]
        wait_status(client, first, "completed")
        assert more(client, first, [12, 25]).status_code == 400
        assert more(client, first, [12, 25], password="wrong").status_code == 400
        accepted = more(client, first, [12, 25], password="secret")
        assert accepted.status_code == 202
        assert "secret" not in accepted.text
        wait_status(client, accepted.json()["job_id"], "completed")
        assert "secret" not in client.get("/v1/jobs?processor=audioreader").text


def test_purging_a_repeated_range_keeps_the_part_another_job_owns(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path) as client:
        first = upload(client, data=pdf_bytes(), pages="0-12").json()["job_id"]
        wait_status(client, first, "completed")
        again = more(client, first, [0, 12]).json()["job_id"]
        wait_status(client, again, "completed")
        assert client.delete(f"/v1/jobs/{again}").status_code == 204
        assert manifest_of(client, first).end_page == 12
        assert client.delete(f"/v1/jobs/{first}").status_code == 204


def test_a_job_still_queued_at_shutdown_comes_back_interrupted(tmp_path: Path) -> None:
    with make_client(tmp_path, "hang") as client:
        first = upload(client, data=pdf_bytes(), pages="0-12").json()["job_id"]
        queued = more(client, first, [12, 25]).json()["job_id"]
        assert status_of(client, queued)["status"] == "pending"
    with make_client(tmp_path) as client:
        job = status_of(client, queued)
        assert job["status"] == "failed" and job["error"] == "interrupted"
        assert more(client, first, [12, 25]).status_code == 202
