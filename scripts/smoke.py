"""End-to-end smoke test of the real backend stack.

Starts the API (one process, TTS runs inside it), uploads a PDF, waits for READY, then exercises the
TTS paragraph-file protocol: request -> poll -> download WAV -> jump forward -> jump back (served from the
cache, no new rendering) -> speed change and return -> error cases -> cancel. Only the process started here
is stopped.

    TTS_PROVIDER=fake uv run --project backend python scripts/smoke.py [--pdf PATH] [--wav out.wav] [--port 8891]
    TTS_PROVIDER=kokoro uv run --project backend --group tts python scripts/smoke.py   # real model
"""

import argparse
import io
import itertools
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
RATE = 24000
DEFAULT_PDF = ROOT / "fixtures" / "sample-document.pdf"
RENDER_TIMEOUT_SECONDS = 180


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"  ok  {message}")


def start_api(
    port: int, data_dir: Path, log_path: Path, provider: str
) -> subprocess.Popen:
    environment = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "TTS_PROVIDER": provider,
        "INGEST_MODE": "native",
        "PDFAR_DATA_DIR": str(data_dir),
        "DAILY_UTILS_PORT": str(port),
    }
    return subprocess.Popen(
        [sys.executable, "-m", "backend.main", "audioreader", "audioreader-tts"],
        cwd=ROOT,
        env=environment,
        stdout=log_path.open("wb"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


def stop_api(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)


def wait_for_health(http: httpx.Client, timeout: float) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if http.get("/health").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    raise TimeoutError("API not reachable")


def ingest(http: httpx.Client, pdf: Path) -> tuple[str, list[dict]]:
    with pdf.open("rb") as handle:
        response = http.post(
            "/v1/jobs",
            files={"file": (pdf.name, handle, "application/pdf")},
            data={"processor": "audioreader"},
        )
    check(response.status_code == 202, "upload accepted (202)")
    job = response.json()
    started = time.time()
    while job["status"] in ("pending", "processing"):
        if time.time() - started > 300:
            raise TimeoutError("ingest timeout")
        time.sleep(0.5)
        job = http.get(f"/v1/jobs/{job['job_id']}").json()
    check(
        job["status"] == "completed",
        f"completed in {time.time() - started:.1f}s ({job['meta']['page_count']} pages)",
    )
    manifest = http.get(f"/v1/jobs/{job['job_id']}/result/manifest.json").json()
    elements = [element for page in manifest["pages"] for element in page["elements"]]
    check(
        len({element["id"] for element in elements}) == len(elements) > 20,
        f"manifest has {len(elements)} elements",
    )
    return job["job_id"], elements


def request_body(
    document_id: str, elements: list[dict], start: str, voice: str, speed: float
) -> dict:
    return {
        "processor": "audioreader-tts",
        "params": {
            "document_id": document_id,
            "voice": voice,
            "speed": speed,
            "start_element_id": start,
            "lookahead": 3,
            "elements": [
                {
                    "id": element["id"],
                    "type": element["type"],
                    "spoken_text": element["spoken_text"],
                }
                for element in elements
            ],
        },
    }


def element_status(status: dict, element_id: str) -> dict:
    return next(part for part in status["parts"] if part["id"] == element_id)


def wait_until_ready(
    http: httpx.Client, request_id: str, element_id: str
) -> tuple[dict, float]:
    started = time.time()
    while time.time() - started < RENDER_TIMEOUT_SECONDS:
        status = http.get(f"/v1/jobs/{request_id}").json()
        element = element_status(status, element_id)
        if element["status"] == "failed":
            raise AssertionError(f"render failed: {element['error']}")
        if element["status"] == "ready":
            return status, time.time() - started
        time.sleep(0.05)
    raise TimeoutError(f"{element_id} never became ready")


def wait_for_window(http: httpx.Client, request_id: str) -> dict:
    started = time.time()
    while time.time() - started < RENDER_TIMEOUT_SECONDS:
        status = http.get(f"/v1/jobs/{request_id}").json()
        if status["status"] in ("completed", "failed"):
            return status
        time.sleep(0.1)
    raise TimeoutError("window never became ready")


def read_wav(content: bytes) -> list[int]:
    with wave.open(io.BytesIO(content)) as reader:
        check(
            (reader.getnchannels(), reader.getsampwidth(), reader.getframerate())
            == (1, 2, RATE),
            "audio is mono 16-bit 24 kHz WAV",
        )
        frames = reader.readframes(reader.getnframes())
    return list(struct.unpack(f"<{len(frames) // 2}h", frames))


def check_spans(element: dict, kind: str, element_id: str) -> None:
    spans = element["spans"]
    check(
        bool(spans) and spans[0]["element_id"] == element_id,
        "spans belong to the requested element",
    )
    check(
        all(
            0
            <= span["start_sample"]
            < span["end_sample"]
            <= element["duration_samples"]
            for span in spans
        ),
        "spans are element-relative and inside the file",
    )
    check(
        all(a["end_sample"] <= b["start_sample"] for a, b in itertools.pairwise(spans)),
        "spans ordered and non-overlapping",
    )
    whole = kind in ("formula", "table")
    check(
        all((span["word_index"] is None) == whole for span in spans),
        "word_index null only for formula/table",
    )


def run(arguments: argparse.Namespace) -> None:
    temporary = Path(tempfile.mkdtemp(prefix="pdfar-smoke-"))
    provider = os.environ.get("TTS_PROVIDER", "fake")
    print(f"smoke: provider={provider} pdf={arguments.pdf.name} tmp={temporary}")
    process = start_api(
        arguments.port, temporary / "data", temporary / "api.log", provider
    )
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{arguments.port}", timeout=60
        ) as http:
            wait_for_health(http, 60)
            details = http.get("/health").json()["details"]
            check(
                details["audioreader-tts"]["available"]
                and details["audioreader"]["ingest"],
                f"health details {details['audioreader']}",
            )
            voices = details["audioreader-tts"]["voices"]
            check(len(voices) > 0, f"{len(voices)} voices from the in-process provider")
            voice = voices[0]["id"]
            document_id, elements = ingest(http, arguments.pdf)
            exercise_tts(http, document_id, elements, voice, arguments.wav)
            exercise_errors(http, document_id, elements, voice)
            check(
                http.delete(f"/v1/jobs/{document_id}").status_code == 204,
                "document deleted",
            )
            cache_files = list((temporary / "data" / "tts-cache").glob("*.wav"))
            check(
                len(cache_files) > 0,
                f"{len(cache_files)} rendered files live in data/tts-cache",
            )
    finally:
        stop_api(process)
        if not arguments.keep:
            shutil.rmtree(temporary, ignore_errors=True)
    print("smoke: all checks passed")


def exercise_tts(
    http: httpx.Client,
    document_id: str,
    elements: list[dict],
    voice: str,
    wav_path: Path,
) -> None:
    kinds = {element["id"]: element["type"] for element in elements}
    first, middle = elements[2]["id"], elements[len(elements) // 2]["id"]
    created = http.post(
        "/v1/jobs", json=request_body(document_id, elements, first, voice, 1.0)
    )
    check(
        created.status_code == 202 and created.json()["processor"] == "audioreader-tts",
        "request created (201)",
    )
    request_id = created.json()["job_id"]
    status, first_latency = wait_until_ready(http, request_id, first)
    print(f"      first paragraph ready after {first_latency:.2f}s")
    audio = http.get(f"/v1/jobs/{request_id}/result/{first}.wav")
    check(
        audio.status_code == 200 and audio.headers["content-type"] == "audio/wav",
        "paragraph file downloaded",
    )
    samples = read_wav(audio.content)
    rms = (sum(value * value for value in samples) / len(samples)) ** 0.5
    check(rms > 100, f"audio non-silent (rms={rms:.0f})")
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    wav_path.write_bytes(audio.content)
    check_spans(element_status(status, first), kinds[first], first)
    ranged = http.get(
        f"/v1/jobs/{request_id}/result/{first}.wav", headers={"Range": "bytes=0-99"}
    )
    check(
        ranged.status_code == 206 and len(ranged.content) == 100,
        "audio Range request (206)",
    )
    window = wait_for_window(http, request_id)
    check(window["status"] == "completed", "lookahead window rendered")
    check(
        window["meta"]["avg_render_seconds"] is not None,
        f"avg render {window['meta']['avg_render_seconds']:.2f}s per paragraph",
    )

    started = time.time()
    http.patch(f"/v1/jobs/{request_id}", json={"params": {"focus_element_id": middle}})
    wait_until_ready(http, request_id, middle)
    print(
        f"      jump forward to a new paragraph ready after {time.time() - started:.2f}s"
    )
    wait_for_window(http, request_id)

    started = time.time()
    patched = http.patch(
        f"/v1/jobs/{request_id}", json={"params": {"focus_element_id": first}}
    ).json()
    audio_again = http.get(f"/v1/jobs/{request_id}/result/{first}.wav")
    back_latency = time.time() - started
    check(
        element_status(patched, first)["status"] == "ready"
        and audio_again.status_code == 200,
        "jump back: ready in the PATCH response",
    )
    check(
        audio_again.content == audio.content,
        f"jump back: same cached file in {back_latency * 1000:.0f} ms",
    )

    other = http.post(
        "/v1/jobs", json=request_body(document_id, elements, first, voice, 1.5)
    ).json()
    wait_for_window(http, other["job_id"])
    slower = element_status(http.get(f"/v1/jobs/{request_id}").json(), first)[
        "duration_samples"
    ]
    faster = element_status(
        http.get(f"/v1/jobs/{other['job_id']}").json(), first
    )["duration_samples"]
    check(
        faster < slower,
        f"speed 1.5 renders shorter audio ({faster} < {slower} samples)",
    )
    back = http.post(
        "/v1/jobs", json=request_body(document_id, elements, first, voice, 1.0)
    ).json()
    check(
        back["status"] == "completed",
        "returning to speed 1.0 is served from the cache immediately",
    )
    for finished in (request_id, other["job_id"], back["job_id"]):
        check(
            http.delete(f"/v1/jobs/{finished}").status_code == 204,
            f"{finished} cancelled",
        )
    check(
        http.get(f"/v1/jobs/{request_id}").status_code == 404,
        "cancelled request is gone (404)",
    )


def exercise_errors(
    http: httpx.Client, document_id: str, elements: list[dict], voice: str
) -> None:
    first = elements[0]["id"]
    unknown_element = http.post(
        "/v1/jobs", json=request_body(document_id, elements, "el_nope", voice, 1.0)
    )
    check(unknown_element.status_code == 404, "unknown start element -> 404")
    unknown_document = http.post(
        "/v1/jobs",
        json=request_body("00000000-0000-0000-0000-000000000000", elements, first, voice, 1.0),
    )
    check(unknown_document.status_code == 404, "unknown document -> 404")
    bad_voice = http.post(
        "/v1/jobs", json=request_body(document_id, elements, first, "nope", 1.0)
    )
    check(bad_voice.status_code == 422, "unknown voice -> 422")
    check(
        http.get("/v1/jobs/00000000-0000-0000-0000-000000000001").status_code == 404, "unknown request -> 404"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument(
        "--wav", type=Path, default=ROOT / "data" / "smoke-paragraph.wav"
    )
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("SMOKE_PORT", "8891"))
    )
    parser.add_argument("--keep", action="store_true")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
