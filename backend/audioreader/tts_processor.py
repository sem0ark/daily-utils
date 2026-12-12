from pathlib import Path
from typing import Any

from pydantic import ValidationError

from backend.audioreader.context import AudioreaderContext, shared_context
from backend.audioreader.contracts import (
    TtsPrioritize,
    TtsRequestCreate,
    TtsState,
)
from backend.audioreader.tts.scheduler import (
    TtsRequest,
    UnknownElementError,
    UnknownRequestError,
)
from backend.jobs import Job, JobRejected
from backend.processor_base import BaseProcessor

PROCESSOR_NAME = "audioreader-tts"
_AUDIO_SUFFIX = ".wav"
_JOB_STATUS = {
    TtsState.QUEUED: "pending",
    TtsState.RENDERING: "processing",
    TtsState.READY: "completed",
    TtsState.FAILED: "failed",
}


def _invalid(error: ValidationError) -> JobRejected:
    return JobRejected(422, str(error.errors(include_url=False)[0]["msg"]))


class TtsProcessor(BaseProcessor):
    """One job per reading session: renders paragraphs around the reader's position."""

    queued = False  # the request is registered while the job is created
    ephemeral = True  # DELETE ends the session

    def __init__(self, context: AudioreaderContext) -> None:
        self.context = context
        self._started = False
        self._request_ids: dict[str, str] = {}

    async def process(self, job: Job, file_path: Path | None) -> None:
        context = self.context
        try:
            body = TtsRequestCreate.model_validate(job.params)
        except ValidationError as error:
            raise _invalid(error) from error
        try:
            directory = context.storage.directory(body.document_id)
        except KeyError as error:
            raise JobRejected(404, "Document not found") from error
        if not directory.is_dir():
            raise JobRejected(404, "Document not found")
        if not context.storage.has_pages(body.document_id):
            raise JobRejected(409, "Document is not ready")
        if not context.tts_available:
            raise JobRejected(503, "TTS unavailable")
        if body.voice not in {voice.id for voice in context.provider.voices()}:
            raise JobRejected(422, f"Unknown voice {body.voice!r}")
        if len({element.id for element in body.elements}) != len(body.elements):
            raise JobRejected(422, "Duplicate element ids")
        if not self._started:
            context.scheduler.start()
            self._started = True
        try:
            request = context.scheduler.create(
                body.document_id,
                body.voice,
                body.speed,
                body.start_element_id,
                body.lookahead,
                body.elements,
            )
        except UnknownElementError as error:
            raise JobRejected(404, "Unknown start element") from error
        self._request_ids[job.job_id] = request.request_id
        job.params = {"document_id": body.document_id}
        self.refresh(job)

    def refresh(self, job: Job) -> None:
        request = self._find(job)
        if request is None or job.cancelled:
            return
        status = self.context.scheduler.status_of(request)
        with job.lock:
            job.status = _JOB_STATUS[status.status]
            job.progress = 100 if status.status == TtsState.READY else 0
            job.meta = {
                "voice": status.voice,
                "speed": status.speed,
                "sample_rate": status.sample_rate,
                "focus_element_id": status.focus_element_id,
                "lookahead": status.lookahead,
                "avg_render_seconds": status.avg_render_seconds,
                "avg_audio_seconds": status.avg_audio_seconds,
            }
            job.parts = [
                {
                    "id": element.element_id,
                    "status": element.status.value,
                    "duration_samples": element.duration_samples,
                    "spans": None
                    if element.spans is None
                    else [span.model_dump() for span in element.spans],
                    "error": element.error,
                }
                for element in status.elements
            ]

    async def update(self, job: Job, params: dict[str, Any]) -> None:
        request = self._find(job)
        if request is None:
            raise JobRejected(404, "Unknown TTS request")
        try:
            body = TtsPrioritize.model_validate(params)
            self.context.scheduler.prioritize(
                request.request_id, body.focus_element_id, body.lookahead
            )
        except ValidationError as error:
            raise _invalid(error) from error
        except UnknownElementError as error:
            raise JobRejected(404, "Unknown element") from error

    async def purge(self, job: Job) -> None:
        request = self._find(job)
        if request is not None:
            self.context.scheduler.cancel(request.request_id)
        self._request_ids.pop(job.job_id, None)

    def resolve_file(self, job: Job, file_name: str) -> Path | None:
        request = self._find(job)
        if request is None or not file_name.endswith(_AUDIO_SUFFIX):
            return None
        try:
            element_job = request.jobs[
                request.position_of(file_name.removesuffix(_AUDIO_SUFFIX))
            ]
        except UnknownElementError:
            return None
        if element_job.status != TtsState.READY:
            raise JobRejected(409, f"Element is {element_job.status.value}")
        cache = self.context.scheduler.cache
        path = cache.audio_path(element_job.key)
        if not path.exists():
            return None
        cache.touch(element_job.key)
        return path

    def health(self) -> dict[str, Any]:
        available = self.context.tts_available
        voices = self.context.provider.voices() if available else []
        return {
            "available": available,
            "voices": [voice.model_dump() for voice in voices],
        }

    async def stop(self) -> None:
        await self.context.scheduler.stop()

    def _find(self, job: Job) -> TtsRequest | None:
        request_id = self._request_ids.get(job.job_id)
        if request_id is None:
            return None
        try:
            return self.context.scheduler.get(request_id)
        except UnknownRequestError:
            return None


def create_processor(context: AudioreaderContext | None = None) -> TtsProcessor:
    return TtsProcessor(context or shared_context())
