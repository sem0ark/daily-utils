import asyncio
import contextlib
import importlib.util
import json
import logging
import shutil
import signal
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pymupdf

from backend.audioreader.context import AudioreaderContext, shared_context
from backend.audioreader.contracts import IngestStage
from backend.audioreader.settings import OCR_INGEST_MODES
from backend.jobs import Job, JobRejected
from backend.processor_base import BaseProcessor

logger = logging.getLogger(__name__)

PROCESSOR_NAME = "audioreader"
_PDF_MAGIC = b"%PDF-"
_ENCRYPTED_SUFFIX = ".pdf.enc"
_KILL_AFTER_SECONDS = 5.0
WorkerCommand = Callable[[Path, str | None], list[str]]


def document_title(file_name: str) -> str:
    if file_name.lower().endswith(_ENCRYPTED_SUFFIX):
        return file_name[: -len(_ENCRYPTED_SUFFIX)] or "document"
    return Path(file_name).stem or "document"


def _is_pdf_upload(file_name: str, header: bytes) -> bool:
    return (
        file_name.lower().endswith((".pdf", _ENCRYPTED_SUFFIX)) and header == _PDF_MAGIC
    )


def _inspect_pdf(source_path: Path, password: str | None) -> tuple[bool, int | None]:
    """Return ``(encrypted, page count)``; reject a missing or wrong password.

    The file is never decrypted to disk: the worker opens it with the password in memory.
    """
    try:
        with pymupdf.open(source_path) as document:
            if document.needs_pass:
                if not password:
                    raise JobRejected(400, "A password is required for encrypted PDFs")
                if not document.authenticate(password):
                    raise JobRejected(400, "Invalid encrypted PDF password or data")
                return True, document.page_count
            return False, document.page_count
    except (RuntimeError, ValueError):
        return (
            False,
            None,
        )  # not parseable here; the ingest worker reports the real error


MIN_CHUNK_PAGES = 10  # page furniture is found by repetition: a chunk needs a few pages
# The frontend asks for 20-page chunks (frontend/.../api/chunkPolicy.ts).


def parse_pages(value: Any, page_count: int | None) -> list[int] | None:
    """Accept ``"START-END"`` or ``[START, END]`` (0-based, END exclusive); None means all.

    The range is cut at the end of the document, and a tail of fewer than
    ``MIN_CHUNK_PAGES`` pages is absorbed, so no chunk is too short to clean up.
    """
    if value in (None, ""):
        return None
    try:
        if isinstance(value, str):
            start, end = (int(part) for part in value.split("-"))
        else:
            start, end = (int(part) for part in value)
    except (TypeError, ValueError) as error:
        raise JobRejected(422, "pages must be START-END") from error
    if start < 0 or end <= start or (page_count is not None and start >= page_count):
        raise JobRejected(400, "pages are outside the document")
    if page_count is not None and (
        end > page_count or page_count - end < MIN_CHUNK_PAGES
    ):
        end = page_count
    return [start, end]


def _restored_job(
    document: dict[str, Any], record: dict[str, Any], paths: list[Path]
) -> Job:
    status = str(record.get("status", "failed"))
    interrupted = status in {"pending", "processing"}
    return Job(
        job_id=record["job_id"],
        processor=PROCESSOR_NAME,
        file_name=record.get("file_name") or "document.pdf",
        created_at=record.get("created_at", ""),
        status="failed" if interrupted else status,
        progress=int(record.get("progress") or 0),
        message="Interrupted" if interrupted else str(record.get("message") or ""),
        error="interrupted" if interrupted else record.get("error"),
        meta={
            "document_id": record["document_id"],
            "title": document.get("title"),
            "stage": None,
            "page_count": document.get("page_count"),
            "encrypted": bool(document.get("encrypted")),
            "pages": record.get("pages"),
        },
        result_paths=paths if status == "completed" else [],
    )


class IngestProcessor(BaseProcessor):
    """Turn an uploaded PDF into a manifest by running the ingest worker subprocess."""

    max_parallel_processes = 1

    def __init__(
        self,
        context: AudioreaderContext,
        worker_command: WorkerCommand | None = None,
        kill_after: float = _KILL_AFTER_SECONDS,
    ) -> None:
        self.context = context
        self.custom_worker = worker_command is not None
        self.worker_command = worker_command or context.settings.worker_command
        self.kill_after = kill_after
        self._current: Job | None = None
        self._worker: asyncio.subprocess.Process | None = None

    # -- request validation ------------------------------------------------

    def validate_upload(self, job: Job, file_path: Path) -> None:
        """The first job of a document: it brings the PDF, and its id names the document."""
        with file_path.open("rb") as handle:
            header = handle.read(len(_PDF_MAGIC))
        if not _is_pdf_upload(job.file_name, header):
            raise JobRejected(415, "Only PDF files are supported")
        encrypted, page_count = _inspect_pdf(file_path, job.private("password"))
        job.meta.update(
            {
                "document_id": job.job_id,
                "title": document_title(job.file_name),
                "stage": IngestStage.QUEUED.value,
                "page_count": page_count,
                "encrypted": encrypted,
                "pages": parse_pages(job.forget("pages"), page_count)
                or ([0, page_count] if page_count else None),
            }
        )

    def validate_params(self, job: Job) -> None:
        """A later job: convert another page range of a document that is already stored."""
        params = job.params
        storage = self.context.storage
        document_id = str(params.get("document_id") or "")
        try:
            document = storage.load_document(document_id)
            source = storage.source_path(document_id)
        except KeyError:
            document = None
        if document is None or not source.is_file():
            raise JobRejected(404, "Document not found")
        page_count = document.get("page_count")
        pages = parse_pages(params.get("pages"), page_count)
        if pages is None:
            raise JobRejected(422, "pages are required")
        password = params.get("password")
        if document.get("encrypted"):
            _inspect_pdf(source, password if isinstance(password, str) else None)
            job.meta["_password"] = password
        job.params = {}
        job.file_name = document.get("file_name") or job.file_name
        job.meta.update(
            {
                "document_id": document_id,
                "title": document.get("title"),
                "stage": IngestStage.QUEUED.value,
                "page_count": page_count,
                "encrypted": bool(document.get("encrypted")),
                "pages": pages,
            }
        )
        # Recorded now, so a job still queued at shutdown comes back as interrupted.
        self.context.storage.save_job(job)

    # -- lifecycle ---------------------------------------------------------

    def restore(self) -> list[Job]:
        storage = self.context.storage
        jobs = []
        for document, record in storage.load_records():
            try:
                document_id = record["document_id"]
                pages = record.get("pages")
                paths = (
                    [
                        storage.part_manifest_path(document_id, *pages),
                        storage.source_path(document_id),
                    ]
                    if pages
                    else []
                )
                job = _restored_job(document, record, [p for p in paths if p.is_file()])
            except (KeyError, TypeError):
                continue
            if job.status == "completed" and not job.result_paths:
                job.status, job.error = "failed", "result missing"
            if job.error == "interrupted":
                storage.save_job(job)
            jobs.append(job)
        return jobs

    async def stop(self) -> None:
        await self._terminate()

    async def cancel(self, job: Job) -> None:
        job.forget("password")
        if self._current is job:
            await self._terminate()
        else:
            self.context.storage.save_job(job)

    async def purge(self, job: Job) -> None:
        document_id = job.meta["document_id"]
        if self.context.storage.delete_job(document_id, job.job_id):
            self.context.scheduler.cancel_document(document_id)

    def health(self) -> dict[str, Any]:
        settings = self.context.settings
        runtime_available = (
            settings.ingest_mode not in OCR_INGEST_MODES
            or importlib.util.find_spec("mlx_vlm") is not None
        )
        return {
            "ingest": runtime_available or self.custom_worker,
            "formulas": settings.formulas_configured,
        }

    # -- processing --------------------------------------------------------

    async def process(self, job: Job, file_path: Path | None) -> None:
        storage = self.context.storage
        document_id = job.meta["document_id"]
        directory = storage.directory(document_id)
        directory.mkdir(parents=True, exist_ok=True)
        if file_path is not None:
            shutil.move(file_path, storage.source_path(document_id))
            storage.save_document(
                document_id,
                {
                    "title": job.meta.get("title"),
                    "file_name": job.file_name,
                    "page_count": job.meta.get("page_count"),
                    "encrypted": bool(job.meta.get("encrypted")),
                },
            )
        with job.lock:
            job.status = "processing"
        storage.save_job(job)
        self._current = job
        try:
            await self._run_worker(job, directory)
        finally:
            self._current = None
            self._worker = None
            if job.meta.get("encrypted"):
                _remove_plaintext_intermediates(directory)
            storage.save_job(job)

    async def _run_worker(self, job: Job, directory: Path) -> None:
        try:
            worker = await asyncio.create_subprocess_exec(
                *self.worker_command(directory, _pages_argument(job)),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=1 << 22,
            )
        except OSError as error:
            self._fail(job, f"cannot start worker: {error}")
            return
        self._worker = worker
        await _send_password(worker, job)
        stderr_tail: deque[str] = deque(maxlen=20)
        drain = asyncio.create_task(_drain(worker, stderr_tail))
        last_error: str | None = None
        done = False
        assert worker.stdout is not None
        try:
            async for raw_line in worker.stdout:
                try:
                    message = json.loads(raw_line)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                kind = message.get("type")
                if kind == "progress":
                    self._on_progress(job, message)
                elif kind == "done":
                    done = message.get("page_count") is not None
                    with job.lock:
                        job.meta["pages"] = message.get("pages") or job.meta.get(
                            "pages"
                        )
                elif kind == "error":
                    last_error = str(message.get("message", "worker error"))
        except (
            asyncio.CancelledError
        ):  # server shutdown: do not leave the worker running
            await self._terminate()
            raise
        finally:
            exit_code = await worker.wait()
            await drain
        if job.cancelled:
            pass  # the part manifest is written last, so a killed worker leaves none
        elif exit_code == 0 and done:
            for line in stderr_tail:
                if (
                    "WARNING" in line
                ):  # e.g. a page whose OCR failed and fell back to native text
                    logger.warning("ingest %s: %s", job.job_id, line)
            self._complete(job)
        else:
            error = last_error or (
                f"worker exited with code {exit_code}"
                if exit_code != 0
                else "worker finished without result"
            )
            logger.warning(
                "ingest %s failed: %s; stderr: %s",
                job.job_id,
                error,
                " | ".join(stderr_tail),
            )
            self._fail(job, error.replace(str(directory), "<document>"))

    def _complete(self, job: Job) -> None:
        storage = self.context.storage
        document_id = job.meta["document_id"]
        pages = job.meta.get("pages")
        try:
            manifest = storage.load_manifest(document_id, *pages)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self._fail(job, f"invalid manifest: {error}")
            return
        with job.lock:
            job.status = "completed"
            job.progress = 100
            job.message = "Ready"
            job.meta = {
                **job.meta,
                "stage": None,
                "page_count": manifest.page_count,
                "pages": [manifest.first_page, manifest.end_page],
            }
            job.result_paths = [
                storage.part_manifest_path(
                    document_id, manifest.first_page, manifest.end_page
                ),
                storage.source_path(document_id),
            ]

    @staticmethod
    def _fail(job: Job, error: str) -> None:
        with job.lock:
            if not job.cancelled:
                job.status = "failed"
                job.message = "Processing failed"
                job.error = error

    @staticmethod
    def _on_progress(job: Job, message: dict[str, Any]) -> None:
        with job.lock:
            if job.cancelled:
                return
            try:
                stage = IngestStage(message.get("stage"))
            except ValueError:
                stage = None
            if stage is not None:
                job.meta = {**job.meta, "stage": stage.value}
                job.message = stage.value
            value = message.get("progress")
            if isinstance(value, int | float):
                job.progress = max(job.progress, min(100, int(float(value) * 100)))

    async def _terminate(self) -> None:
        worker = self._worker
        if worker is None or worker.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            worker.send_signal(signal.SIGTERM)
        try:
            await asyncio.wait_for(worker.wait(), self.kill_after)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                worker.kill()
            await worker.wait()


async def _send_password(worker: asyncio.subprocess.Process, job: Job) -> None:
    """Hand the PDF password to the worker over stdin (never argv or disk), then forget it."""
    password = job.forget("password") or ""
    if worker.stdin is None:
        return
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
        worker.stdin.write(f"{password}\n".encode())
        await worker.stdin.drain()
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
        worker.stdin.close()


def _pages_argument(job: Job) -> str | None:
    pages = job.meta.get("pages")
    return f"{pages[0]}-{pages[1]}" if pages else None


def _remove_plaintext_intermediates(directory: Path) -> None:
    """Page images and OCR text of an encrypted PDF must not outlive the run."""
    shutil.rmtree(directory / "pages", ignore_errors=True)
    shutil.rmtree(directory / "ocr", ignore_errors=True)


async def _drain(worker: asyncio.subprocess.Process, stderr_tail: deque[str]) -> None:
    if worker.stderr is None:
        return
    async for line in worker.stderr:
        stderr_tail.append(line.decode(errors="replace").rstrip())


def create_processor(
    context: AudioreaderContext | None = None,
    worker_command: WorkerCommand | None = None,
) -> IngestProcessor:
    return IngestProcessor(context or shared_context(), worker_command)
