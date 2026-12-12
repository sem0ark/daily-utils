import asyncio

import httpx
import pymupdf
import pytest
from backend.api import create_app
from backend.files.encrypted_pdf import decrypt_pdf


def make_pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Daily Utils end-to-end test")
    content = document.tobytes()
    document.close()
    return content


@pytest.mark.anyio
async def test_encode_pdf_api_end_to_end() -> None:
    app = create_app(["encode-pdf"])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/jobs",
            files={"file": ("document.pdf", make_pdf(), "application/pdf")},
            data={"processor": "encode-pdf", "password": "test-password"},
        )
        assert response.status_code == 202
        job_id = response.json()["job_id"]

        for _ in range(100):
            status = await client.get(f"/v1/jobs/{job_id}")
            assert status.status_code == 200
            if status.json()["status"] in {"completed", "failed"}:
                break
            await asyncio.sleep(0.01)

        assert status.json()["status"] == "completed", status.json()
        result = await client.get(f"/v1/jobs/{job_id}/result")
        assert result.status_code == 200
        artifact = result.json()["files"][0]
        assert artifact["name"] == "document.pdf.enc"

        download = await client.get(f"/v1/jobs/{job_id}/result/{artifact['file_name']}")
        assert download.status_code == 200
        assert decrypt_pdf(download.content, "test-password").startswith(b"%PDF")
