import asyncio
import logging
import secrets
import time
from collections import deque
from dataclasses import dataclass, field

from backend.audioreader.contracts import (
    SAMPLE_RATE,
    TTS_BACKWARD_NEIGHBOURS,
    Segment,
    TtsElement,
    TtsElementStatus,
    TtsRequestStatus,
    TtsState,
)
from backend.audioreader.tts.cache import AudioCache, CachedAudio, cache_key
from backend.audioreader.tts.provider import SpeechStreamProvider
from backend.audioreader.tts.render import render_element
from backend.resource_guard import acquire_compute_lock

_logger = logging.getLogger("pdfar.tts.scheduler")

_SWEEP_EVERY_RENDERS = 20
_STATISTICS_WINDOW = 20


class UnknownRequestError(KeyError):
    pass


class UnknownElementError(KeyError):
    pass


def priority_order(
    element_count: int,
    focus: int,
    lookahead: int,
    backward: int = TTS_BACKWARD_NEIGHBOURS,
) -> list[int]:
    forward = range(focus, min(element_count, focus + lookahead + 1))
    behind = range(focus - 1, max(-1, focus - backward - 1), -1)
    return [*forward, *behind]


@dataclass
class ElementJob:
    segment: Segment
    key: str
    voice: str
    speed: float
    status: TtsState = TtsState.QUEUED
    audio: CachedAudio | None = None
    error: str | None = None


@dataclass
class TtsRequest:
    request_id: str
    document_id: str
    voice: str
    speed: float
    jobs: list[ElementJob]
    focus: int
    lookahead: int
    touched: int = 0
    positions: dict[str, int] = field(default_factory=dict)

    def window(self) -> list[int]:
        return priority_order(len(self.jobs), self.focus, self.lookahead)

    def position_of(self, element_id: str) -> int:
        try:
            return self.positions[element_id]
        except KeyError as error:
            raise UnknownElementError(element_id) from error

    def state(self) -> TtsState:
        window_jobs = [self.jobs[index] for index in self.window()]
        statuses = {job.status for job in window_jobs}
        if self.jobs[self.focus].status == TtsState.FAILED:
            return TtsState.FAILED
        if not statuses & {TtsState.QUEUED, TtsState.RENDERING}:
            return TtsState.READY
        if statuses & {TtsState.READY, TtsState.RENDERING}:
            return TtsState.RENDERING
        return TtsState.QUEUED


class _RenderStatistics:
    def __init__(self) -> None:
        self._samples: deque[tuple[float, float]] = deque(maxlen=_STATISTICS_WINDOW)

    def record(self, render_seconds: float, audio_seconds: float) -> None:
        self._samples.append((render_seconds, audio_seconds))

    def average_render_seconds(self) -> float | None:
        if not self._samples:
            return None
        return sum(render for render, _ in self._samples) / len(self._samples)

    def average_audio_seconds(self) -> float | None:
        if not self._samples:
            return None
        return sum(audio for _, audio in self._samples) / len(self._samples)


def _new_request_id() -> str:
    return "req_" + secrets.token_hex(6)


class TtsScheduler:
    """Renders paragraphs of active requests into the audio cache, most urgent paragraph first.

    Single worker: one paragraph renders at a time (the real model is single-threaded). Everything
    below runs on the event loop; blocking disk work goes through `asyncio.to_thread`.
    """

    def __init__(
        self,
        provider: SpeechStreamProvider,
        provider_name: str,
        cache: AudioCache,
    ) -> None:
        self.provider = provider
        self.provider_name = provider_name
        self.cache = cache
        self.statistics = _RenderStatistics()
        self._requests: dict[str, TtsRequest] = {}
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._touch_counter = 0
        self._renders_since_sweep = 0

    def start(self) -> None:
        self.cache.sweep(set())
        self._worker = asyncio.create_task(self._run())

    async def stop(self) -> None:
        worker, self._worker = self._worker, None
        if worker is None:
            return
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    def create(
        self,
        document_id: str,
        voice: str,
        speed: float,
        start_element_id: str,
        lookahead: int,
        elements: list[TtsElement],
    ) -> TtsRequest:
        jobs = [self._job_for(element, voice, speed) for element in elements]
        positions = {element.id: index for index, element in enumerate(elements)}
        if start_element_id not in positions:
            raise UnknownElementError(start_element_id)
        request = TtsRequest(
            request_id=_new_request_id(),
            document_id=document_id,
            voice=voice,
            speed=speed,
            jobs=jobs,
            focus=positions[start_element_id],
            lookahead=lookahead,
            positions=positions,
        )
        self._requests[request.request_id] = request
        self._prioritized(request)
        return request

    def _job_for(self, element: TtsElement, voice: str, speed: float) -> ElementJob:
        segment = Segment(
            element_id=element.id, type=element.type, spoken_text=element.spoken_text
        )
        key = cache_key(
            self.provider_name, voice, speed, element.type, element.spoken_text
        )
        return ElementJob(segment=segment, key=key, voice=voice, speed=speed)

    def get(self, request_id: str) -> TtsRequest:
        try:
            return self._requests[request_id]
        except KeyError as error:
            raise UnknownRequestError(request_id) from error

    def prioritize(
        self, request_id: str, focus_element_id: str, lookahead: int | None
    ) -> TtsRequest:
        """Moves the focus; finished paragraphs stay finished, cached ones become ready immediately."""
        request = self.get(request_id)
        request.focus = request.position_of(focus_element_id)
        request.lookahead = lookahead or request.lookahead
        self._prioritized(request)
        return request

    def cancel(self, request_id: str) -> None:
        self.get(request_id)
        del self._requests[request_id]

    def cancel_document(self, document_id: str) -> int:
        doomed = [
            request_id
            for request_id, request in self._requests.items()
            if request.document_id == document_id
        ]
        for request_id in doomed:
            del self._requests[request_id]
        return len(doomed)

    def _prioritized(self, request: TtsRequest) -> None:
        self._touch_counter += 1
        request.touched = self._touch_counter
        self._adopt_cached(request)
        self._wake.set()

    def _adopt_cached(self, request: TtsRequest) -> None:
        for index in request.window():
            job = request.jobs[index]
            if job.status != TtsState.QUEUED:
                continue
            cached = self.cache.load(job.key)
            if cached is not None:
                job.status, job.audio = TtsState.READY, cached

    def status_of(self, request: TtsRequest) -> TtsRequestStatus:
        window = set(request.window())
        return TtsRequestStatus(
            request_id=request.request_id,
            document_id=request.document_id,
            voice=request.voice,
            speed=request.speed,
            status=request.state(),
            focus_element_id=request.jobs[request.focus].segment.element_id,
            lookahead=request.lookahead,
            avg_render_seconds=self.statistics.average_render_seconds(),
            avg_audio_seconds=self.statistics.average_audio_seconds(),
            elements=[
                _element_status(job, index in window)
                for index, job in enumerate(request.jobs)
            ],
        )

    def _next_job(self) -> ElementJob | None:
        newest_first = sorted(
            self._requests.values(), key=lambda request: request.touched, reverse=True
        )
        for request in newest_first:
            for index in request.window():
                job = request.jobs[index]
                if job.status == TtsState.QUEUED:
                    return job
        return None

    def _pinned_keys(self) -> set[str]:
        return {job.key for request in self._requests.values() for job in request.jobs}

    async def _run(self) -> None:
        while True:
            job = self._next_job()
            if job is None:
                self._wake.clear()
                await self._wake.wait()
                continue
            await self._render(job)

    async def _render(self, job: ElementJob) -> None:
        job.status = TtsState.RENDERING
        started = time.monotonic()
        try:
            async with acquire_compute_lock(f"TTS rendering {job.segment.element_id}"):
                rendered = await render_element(
                    self.provider, job.segment, job.voice, job.speed
                )
            job.audio = await asyncio.to_thread(
                self.cache.store, job.key, rendered.pcm, rendered.spans
            )
        except asyncio.CancelledError:
            job.status = TtsState.QUEUED
            raise
        except Exception as error:  # noqa: BLE001 - any provider failure must fail one paragraph, not the worker
            _logger.warning("render failed for %s: %s", job.segment.element_id, error)
            job.status, job.error = TtsState.FAILED, str(error) or type(error).__name__
            return
        job.status = TtsState.READY
        elapsed = time.monotonic() - started
        self.statistics.record(elapsed, job.audio.duration_samples / SAMPLE_RATE)
        await self._sweep_sometimes()

    async def _sweep_sometimes(self) -> None:
        self._renders_since_sweep += 1
        if self._renders_since_sweep < _SWEEP_EVERY_RENDERS:
            return
        self._renders_since_sweep = 0
        await asyncio.to_thread(self.cache.sweep, self._pinned_keys())


def _element_status(job: ElementJob, in_window: bool) -> TtsElementStatus:
    audio = job.audio if job.status == TtsState.READY else None
    return TtsElementStatus(
        element_id=job.segment.element_id,
        status=job.status,
        duration_samples=audio.duration_samples if audio else None,
        spans=audio.spans if audio and in_window else None,
        error=job.error,
    )
