import shutil
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from backend.api import create_app as create_daily_utils_app
from backend.audioreader.context import create_context
from backend.audioreader.ingest_processor import IngestProcessor
from backend.audioreader.settings import Settings
from backend.audioreader.storage import Storage
from backend.audioreader.tts.provider import SpeechStreamProvider
from backend.audioreader.tts_processor import TtsProcessor
from fastapi import FastAPI


def make_ready_document(settings: Settings, ready: bool = True) -> str:
    storage = Storage(settings.data_dir)
    document_id = str(uuid.uuid4())
    storage.directory(document_id).mkdir(parents=True)
    storage.save_document(
        document_id,
        {"title": "t", "file_name": "t.pdf", "page_count": 1, "encrypted": False},
    )
    if ready:
        target = storage.part_manifest_path(document_id, 0, 1)
        target.parent.mkdir(parents=True)
        shutil.copy(FIXTURE_MANIFEST, target)
    return document_id


FIXTURE_MANIFEST = (
    Path(__file__).resolve().parent / "contract_fixtures" / "manifest.json"
)

WORKER_SOURCE = """
import json, shutil, signal, sys, time
from pathlib import Path
directory = Path(sys.argv[1]); mode = sys.argv[2]; fixture = sys.argv[3]
pages = [int(n) for n in sys.argv[4].split("-")] if len(sys.argv) > 4 and sys.argv[4] else [0, 1]
def emit(**m):
    print(json.dumps(m), flush=True)
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
else:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
if mode == "ok":
    emit(type="progress", stage="ocr", progress=0.5)
    emit(type="progress", stage="align", progress=0.3)  # not monotonic: API must clamp
    manifest = json.loads(Path(fixture).read_text())
    template = manifest["pages"][0]
    document = directory / "document.json"
    known = json.loads(document.read_text()).get("page_count") if document.exists() else None
    manifest["page_count"] = known or max(pages[1], manifest["page_count"])
    manifest["page_sizes"] = [[612, 792]] * manifest["page_count"]
    manifest["first_page"], manifest["end_page"] = pages
    manifest["pages"] = [{**template, "index": i} for i in range(*pages)]
    target = directory / "parts" / f"{pages[0]:05d}-{pages[1]:05d}"
    target.mkdir(parents=True, exist_ok=True)
    (target / "manifest.json").write_text(json.dumps(manifest))
    emit(type="done", page_count=manifest["page_count"], pages=pages)
elif mode == "fail":
    emit(type="progress", stage="rasterize", progress=0.05)
    emit(type="error", message="boom", retryable=False)
    sys.exit(1)
elif mode == "crash":
    sys.exit(3)
elif mode in ("hang", "stubborn"):
    emit(type="progress", stage="ocr", progress=0.2)
    time.sleep(60)
"""


def worker_command_for(
    tmp_path: Path, mode: str | dict[str, str]
) -> Callable[[Path, str | None], list[str]]:
    script = tmp_path / "fake_worker.py"
    script.write_text(WORKER_SOURCE)

    def command(directory: Path, pages: str | None = None) -> list[str]:
        chosen = mode if isinstance(mode, str) else mode.get("mode", "ok")
        return [
            sys.executable,
            str(script),
            str(directory),
            chosen,
            str(FIXTURE_MANIFEST),
            pages or "",
        ]

    return command


def wait_until(
    predicate: Callable[[], bool], timeout: float = 10.0, interval: float = 0.05
) -> bool:

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(interval)
    return False


def create_app(
    settings: Settings,
    worker_command: Callable[[Path, str | None], list[str]] | None = None,
    tts_provider: SpeechStreamProvider | None = None,
    kill_after: float = 5.0,
) -> FastAPI:
    context = create_context(settings, tts_provider)
    return create_daily_utils_app(
        prepared_processors={
            "audioreader": IngestProcessor(context, worker_command, kill_after),
            "audioreader-tts": TtsProcessor(context),
        }
    )
