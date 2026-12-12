import asyncio
from pathlib import Path

import pytest
from backend.audioreader.contracts import ElementType, TtsElement, TtsState
from backend.audioreader.tts.cache import AudioCache
from backend.audioreader.tts.fake import FakeProvider
from backend.audioreader.tts.scheduler import (
    TtsRequest,
    TtsScheduler,
    UnknownElementError,
    UnknownRequestError,
    priority_order,
)
from backend.resource_guard import COMPUTE_LOCK


class _RecordingProvider(FakeProvider):
    def __init__(self, failing_texts: tuple[str, ...] = ()) -> None:
        self.rendered: list[str] = []
        self.failing_texts = failing_texts

    async def synthesize(self, segments, voice, speed):
        for segment in segments:
            self.rendered.append(segment.element_id)
            if segment.spoken_text in self.failing_texts:
                raise RuntimeError("boom")
        async for result in FakeProvider.synthesize(self, segments, voice, speed):
            yield result


def _make_elements(element_count: int = 10) -> list[TtsElement]:
    return [
        TtsElement(
            id=f"el_{index:03}", type=ElementType.TEXT, spoken_text=f"para {index} text"
        )
        for index in range(element_count)
    ]


def _make_scheduler(tmp_path: Path, provider: _RecordingProvider) -> TtsScheduler:
    cache = AudioCache(tmp_path / "cache", ttl_seconds=3600, max_bytes=10**9)
    return TtsScheduler(provider, "fake", cache)


def _create_request(
    scheduler: TtsScheduler,
    start: str = "el_000",
    speed: float = 1.0,
    lookahead: int = 2,
    elements: list[TtsElement] | None = None,
) -> TtsRequest:
    return scheduler.create(
        "doc_1", "fake_a", speed, start, lookahead, elements or _make_elements()
    )


async def _wait_for_state(
    scheduler: TtsScheduler, request: TtsRequest, wanted: TtsState
) -> None:
    async with asyncio.timeout(5):
        while request.state() != wanted:
            await asyncio.sleep(0.005)


async def test_tts_waits_for_shared_compute_lock(
    tmp_path: Path, provider: _RecordingProvider
):
    scheduler = TtsScheduler(
        provider, "fake", AudioCache(tmp_path / "cache", 3600, 10**9)
    )
    await COMPUTE_LOCK.acquire()
    scheduler.start()
    request = _create_request(scheduler, lookahead=1)
    await asyncio.sleep(0.02)
    assert provider.rendered == []
    COMPUTE_LOCK.release()
    await _wait_for_state(scheduler, request, TtsState.READY)
    await scheduler.stop()


@pytest.fixture
async def provider() -> _RecordingProvider:
    return _RecordingProvider()


@pytest.fixture
async def scheduler(tmp_path: Path, provider: _RecordingProvider):
    instance = _make_scheduler(tmp_path, provider)
    instance.start()
    yield instance
    await instance.stop()


@pytest.mark.parametrize(
    ("count", "focus", "lookahead", "backward", "expected"),
    [
        (10, 0, 2, 2, [0, 1, 2]),
        (10, 5, 3, 2, [5, 6, 7, 8, 4, 3]),
        (10, 9, 3, 2, [9, 8, 7]),
        (3, 1, 10, 2, [1, 2, 0]),
        (1, 0, 4, 2, [0]),
        (10, 5, 0, 0, [5]),
    ],
)
def test_priority_order(count, focus, lookahead, backward, expected):
    assert priority_order(count, focus, lookahead, backward) == expected


async def test_renders_focus_first_then_forward_then_backward(scheduler, provider):
    request = _create_request(scheduler, start="el_005", lookahead=2)
    await _wait_for_state(scheduler, request, TtsState.READY)
    assert provider.rendered == ["el_005", "el_006", "el_007", "el_004", "el_003"]


async def test_nothing_outside_the_window_is_rendered(scheduler, provider):
    request = _create_request(scheduler, start="el_000", lookahead=1)
    await _wait_for_state(scheduler, request, TtsState.READY)
    assert provider.rendered == ["el_000", "el_001"]


async def test_reprioritize_renders_new_focus_next_without_redoing_finished_work(
    scheduler, provider
):
    request = _create_request(scheduler, start="el_000", lookahead=1)
    await _wait_for_state(scheduler, request, TtsState.READY)
    scheduler.prioritize(request.request_id, "el_008", None)
    await _wait_for_state(scheduler, request, TtsState.READY)
    assert provider.rendered == [
        "el_000",
        "el_001",
        "el_008",
        "el_009",
        "el_007",
        "el_006",
    ]


async def test_jump_back_to_rendered_paragraph_is_ready_immediately(
    scheduler, provider
):
    request = _create_request(scheduler, start="el_000", lookahead=1)
    await _wait_for_state(scheduler, request, TtsState.READY)
    scheduler.prioritize(request.request_id, "el_001", None)
    status = scheduler.status_of(request)
    assert status.elements[1].status == TtsState.READY and provider.rendered == [
        "el_000",
        "el_001",
    ]


async def test_second_request_with_same_voice_and_speed_hits_the_cache(
    scheduler, provider
):
    first = _create_request(scheduler, lookahead=2)
    await _wait_for_state(scheduler, first, TtsState.READY)
    renders_before = len(provider.rendered)
    second = _create_request(scheduler, lookahead=2)
    assert second.state() == TtsState.READY and len(provider.rendered) == renders_before


async def test_speed_change_renders_new_files(scheduler, provider):
    first = _create_request(scheduler, lookahead=1, speed=1.0)
    await _wait_for_state(scheduler, first, TtsState.READY)
    second = _create_request(scheduler, lookahead=1, speed=1.5)
    assert second.state() != TtsState.READY
    await _wait_for_state(scheduler, second, TtsState.READY)
    assert len(provider.rendered) == 4


async def test_returning_to_previous_speed_reuses_files(scheduler, provider):
    first = _create_request(scheduler, lookahead=1, speed=1.0)
    await _wait_for_state(scheduler, first, TtsState.READY)
    scheduler.cancel(first.request_id)
    other = _create_request(scheduler, lookahead=1, speed=1.5)
    await _wait_for_state(scheduler, other, TtsState.READY)
    back = _create_request(scheduler, lookahead=1, speed=1.0)
    assert back.state() == TtsState.READY and len(provider.rendered) == 4


async def test_newest_request_is_served_first(scheduler, provider):
    older = _create_request(scheduler, start="el_000", lookahead=0 + 1)
    newer = _create_request(scheduler, start="el_005", lookahead=1, speed=1.5)
    await _wait_for_state(scheduler, newer, TtsState.READY)
    await _wait_for_state(scheduler, older, TtsState.READY)
    assert provider.rendered.index("el_005") < provider.rendered.index("el_001")


async def test_failed_paragraph_is_reported_and_others_continue(tmp_path):
    provider = _RecordingProvider(failing_texts=("para 1 text",))
    scheduler = _make_scheduler(tmp_path, provider)
    scheduler.start()
    try:
        request = _create_request(scheduler, start="el_000", lookahead=2)
        async with asyncio.timeout(5):
            while TtsState.QUEUED in {job.status for job in request.jobs[:3]}:
                await asyncio.sleep(0.005)
        statuses = [
            element.status for element in scheduler.status_of(request).elements[:3]
        ]
    finally:
        await scheduler.stop()
    assert statuses == [TtsState.READY, TtsState.FAILED, TtsState.READY]


async def test_failure_message_is_exposed(tmp_path):
    provider = _RecordingProvider(failing_texts=("para 0 text",))
    scheduler = _make_scheduler(tmp_path, provider)
    scheduler.start()
    try:
        request = _create_request(scheduler, lookahead=1)
        await _wait_for_state(scheduler, request, TtsState.FAILED)
        status = scheduler.status_of(request)
    finally:
        await scheduler.stop()
    assert (status.status, status.elements[0].error) == (TtsState.FAILED, "boom")


async def test_status_exposes_spans_only_inside_the_window(scheduler):
    request = _create_request(scheduler, start="el_000", lookahead=1)
    await _wait_for_state(scheduler, request, TtsState.READY)
    scheduler.prioritize(request.request_id, "el_008", None)
    elements = scheduler.status_of(request).elements
    assert (elements[0].status, elements[0].spans, elements[1].spans) == (
        TtsState.READY,
        None,
        None,
    )


async def test_statistics_are_reported_after_renders(scheduler):
    request = _create_request(scheduler, lookahead=1)
    await _wait_for_state(scheduler, request, TtsState.READY)
    status = scheduler.status_of(request)
    assert status.avg_render_seconds is not None and status.avg_audio_seconds > 0


async def test_cancel_removes_request(scheduler):
    request = _create_request(scheduler)
    scheduler.cancel(request.request_id)
    with pytest.raises(UnknownRequestError):
        scheduler.get(request.request_id)


async def test_cancel_unknown_request_raises(scheduler):
    with pytest.raises(UnknownRequestError):
        scheduler.cancel("req_nope")


async def test_cancel_document_cancels_only_its_requests(scheduler):
    kept = scheduler.create("doc_2", "fake_a", 1.0, "el_000", 1, _make_elements())
    _create_request(scheduler)
    cancelled = scheduler.cancel_document("doc_1")
    assert (cancelled, scheduler.get(kept.request_id) is kept) == (1, True)


async def test_unknown_start_element_is_rejected(scheduler):
    with pytest.raises(UnknownElementError):
        _create_request(scheduler, start="el_nope")


async def test_unknown_focus_element_is_rejected(scheduler):
    request = _create_request(scheduler)
    with pytest.raises(UnknownElementError):
        scheduler.prioritize(request.request_id, "el_nope", None)


async def test_cancelled_requests_stop_getting_new_renders(scheduler, provider):
    request = _create_request(scheduler, lookahead=5)
    scheduler.cancel(request.request_id)
    await asyncio.sleep(0.2)
    assert len(provider.rendered) <= 1
