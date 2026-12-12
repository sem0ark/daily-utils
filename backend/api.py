import logging
import mimetypes
import tempfile
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.datastructures import UploadFile

from backend.config import MAX_FILE_SIZE, allowed_origins
from backend.jobs import ACTIVE_STATUSES, Job, JobRejected, JobStore
from backend.processor_base import BaseProcessor
from backend.processors import PROCESSOR_FACTORIES, ProcessorQueue

logger = logging.getLogger(__name__)

_AUDIO_CACHE_CONTROL = "private, max-age=3600"

mimetypes.add_type("audio/wav", ".wav")  # platform tables disagree (audio/x-wav)


class JobCreate(BaseModel):
    processor: str
    params: dict[str, Any] = {}


class JobUpdate(BaseModel):
    params: dict[str, Any]


def _rejection(rejection: JobRejected) -> HTTPException:
    return HTTPException(rejection.status_code, rejection.detail)


async def _save_upload(upload: UploadFile, job: Job) -> Path:
    """Stream an upload to a temporary file, enforcing the size limit."""
    suffix = Path(upload.filename or "upload").suffix or ".bin"
    temporary = Path(tempfile.gettempdir()) / f"{job.job_id}{suffix}"
    size = 0
    with temporary.open("wb") as output:
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_FILE_SIZE:
                temporary.unlink(missing_ok=True)
                raise HTTPException(413, "File is too large")
            output.write(chunk)
    if size == 0:
        temporary.unlink(missing_ok=True)
        raise HTTPException(400, "File is empty")
    logger.info(f"File accepted for job {job.job_id}: {size / (1024 * 1024):.2f}MB")
    return temporary


def _result_response(path: Path, download: bool) -> FileResponse:
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    headers = (
        {"Cache-Control": _AUDIO_CACHE_CONTROL}
        if media_type.startswith("audio/")
        else {}
    )
    return FileResponse(
        path,
        media_type=media_type,
        filename=path.name,
        content_disposition_type="attachment" if download else "inline",
        headers=headers,
    )


def create_app(
    supported_processors: list[str] | None = None,
    prepared_processors: dict[str, BaseProcessor] | None = None,
) -> FastAPI:
    """Build an API exposing only the processors selected at startup.

    ``prepared_processors`` supplies already configured instances (tests) instead of
    the default factories.
    """
    prepared = prepared_processors or {}
    selected = set(supported_processors or [])
    unsupported = selected - PROCESSOR_FACTORIES.keys()
    if unsupported:
        names = ", ".join(sorted(unsupported))
        raise ValueError(f"Unsupported processors: {names}")

    store = JobStore()
    processors: dict[str, ProcessorQueue] = {
        name: ProcessorQueue(prepared.get(name) or PROCESSOR_FACTORIES[name]())
        for name in sorted(selected | prepared.keys())
    }

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        """Restore persisted jobs, and stop every processor on shutdown."""
        for queue in processors.values():
            for job in queue.processor.restore():
                store.add(job)
        yield
        for queue in processors.values():
            await queue.stop()

    app = FastAPI(
        title="Daily Utils Local API",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins(),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def add_private_network_header(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Allow browser clients to call the local API from private networks."""
        response = await call_next(request)
        response.headers["Access-Control-Allow-Private-Network"] = "true"

        return response

    def require_job(job_id: str) -> Job:
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        return job

    def status_of(job: Job) -> dict[str, Any]:
        processors[job.processor].processor.refresh(job)
        return job.status_response()

    def require_processor(name: str) -> ProcessorQueue:
        if name not in processors:
            logger.warning(f"Rejected request: processor '{name}' not enabled")
            raise HTTPException(400, "Processor is not enabled")
        return processors[name]

    async def create_file_job(form: Any) -> dict[str, Any]:
        upload = form.get("file")
        processor = str(form.get("processor") or "")
        if not isinstance(upload, UploadFile):
            raise HTTPException(422, "A file is required")
        queue = require_processor(processor)
        file_name = upload.filename or "upload"
        job = store.create(processor, file_name)
        for (
            field_name,
            value,
        ) in form.items():  # extra text fields stay private to the processor
            if isinstance(value, str) and field_name != "processor" and value:
                job.meta[f"_{field_name}"] = value
        temporary: Path | None = None
        try:
            temporary = await _save_upload(upload, job)
            queue.processor.validate_upload(job, temporary)
            await queue.enqueue(job, temporary)
        except BaseException as error:
            store.remove(job.job_id)
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            if isinstance(error, JobRejected):
                raise _rejection(error) from error
            raise
        return status_of(job)

    async def create_json_job(request: Request) -> dict[str, Any]:
        try:
            body = JobCreate.model_validate(await request.json())
        except (ValidationError, ValueError) as error:
            raise HTTPException(422, "Invalid job request") from error
        queue = require_processor(body.processor)
        job = store.create(body.processor, body.processor)
        job.params = body.params
        try:
            queue.processor.validate_params(job)
            await queue.enqueue(job, None)
        except JobRejected as rejection:
            store.remove(job.job_id)
            raise _rejection(rejection) from rejection
        return status_of(job)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        """Report API availability and what each enabled processor can do."""

        return {
            "status": "ok",
            "processors": sorted(processors),
            "details": {
                name: queue.processor.health() for name, queue in processors.items()
            },
        }

    @app.post("/v1/jobs", status_code=202)
    async def create_job(request: Request) -> dict[str, Any]:
        """Create a job from a multipart upload or from a JSON body."""
        if request.headers.get("content-type", "").startswith("application/json"):
            return await create_json_job(request)
        return await create_file_job(await request.form())

    @app.get("/v1/jobs")
    async def list_jobs(processor: str) -> list[dict[str, Any]]:
        """List all retained jobs for a processor, including active jobs."""
        require_processor(processor)
        return [status_of(job) for job in store.list(processor)]

    @app.get("/v1/jobs/{job_id}")
    async def get_job(job_id: str) -> dict[str, Any]:
        """Return progress information for one submitted job."""
        return status_of(require_job(job_id))

    @app.patch("/v1/jobs/{job_id}")
    async def update_job(job_id: str, body: JobUpdate) -> dict[str, Any]:
        """Change the parameters of a running job."""
        job = require_job(job_id)
        try:
            await processors[job.processor].processor.update(job, body.params)
        except JobRejected as rejection:
            raise _rejection(rejection) from rejection
        return status_of(job)

    @app.get("/v1/jobs/{job_id}/result")
    async def get_result(job_id: str) -> Response:
        """Return completed OCR pages or explain why they are unavailable."""
        job = require_job(job_id)

        with job.lock:
            if job.status != "completed":
                raise HTTPException(409, "Job not completed")
            if job.processor in {"pdf-to-png-archive", "encode-pdf"}:
                files = [
                    {
                        "name": path.name
                        if job.processor == "encode-pdf"
                        else f"{Path(job.file_name).stem}-images-{index:03d}.zip",
                        "file_name": path.name,
                        "url": f"/v1/jobs/{job_id}/result/{path.name}",
                    }
                    for index, path in enumerate(job.result_paths, start=1)
                    if path.is_file()
                ]
                if not files:
                    raise HTTPException(404, "Job result not found")
                return JSONResponse(content={"files": files})
            return JSONResponse(content={"pages": job.pages})

    @app.get("/v1/jobs/{job_id}/result/{file_name}")
    async def get_result_file(
        job_id: str, file_name: str, download: bool = False
    ) -> Response:
        """Serve one result file, with HTTP ranges, as soon as it is ready."""
        job = require_job(job_id)
        if Path(file_name).name != file_name:
            raise HTTPException(400, "Invalid result filename")
        try:
            path = processors[job.processor].processor.resolve_file(job, file_name)
        except JobRejected as rejection:
            raise _rejection(rejection) from rejection
        if path is None or not path.is_file():
            raise HTTPException(404, "Job result not found")
        return _result_response(path, download)

    @app.delete("/v1/jobs/{job_id}", status_code=204)
    async def delete_job(job_id: str) -> None:
        """Cancel an active job; remove a finished one (and its files)."""
        job = require_job(job_id)
        processor = processors[job.processor].processor
        with job.lock:
            was_active = job.status in ACTIVE_STATUSES
            if was_active:
                job.cancelled = True
                job.status = "cancelled"
                job.message = "Cancelled"
        if was_active:
            await processor.cancel(job)
        if not was_active or processor.ephemeral:
            await processor.purge(job)
            store.remove(job_id)

    return app
