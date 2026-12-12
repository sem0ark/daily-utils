import asyncio
import io
import wave

import pytest
from backend.audioreader.contracts import ElementType, Segment
from backend.audioreader.tts.fake import FakeProvider
from backend.audioreader.tts.kokoro import KokoroProvider
from backend.audioreader.tts.provider import (
    AudioSegmentResult,
    get_provider,
    provider_available,
)
from backend.audioreader.tts.render import RenderError, element_spans, render_element
from backend.audioreader.tts.wav import pcm_to_wav


def _make_segment(
    spoken_text: str = "x y z", element_type: ElementType = ElementType.TEXT
) -> Segment:
    return Segment(element_id="a", type=element_type, spoken_text=spoken_text)


class _SilentProvider(FakeProvider):
    async def synthesize(self, segments, voice, speed):
        yield AudioSegmentResult("a", b"", [])


async def _synthesize_kokoro() -> list[AudioSegmentResult]:
    segments = [_make_segment("Hello there, world.")]
    return [
        result
        async for result in KokoroProvider().synthesize(segments, "af_heart", 1.0)
    ]


async def _synthesize_once(voice: str, speed: float) -> AudioSegmentResult:
    results = [
        result
        async for result in FakeProvider().synthesize([_make_segment()], voice, speed)
    ]
    return results[0]


async def test_voice_changes_pitch_and_is_deterministic():
    first = await _synthesize_once("fake_a", 1.0)
    other_voice = await _synthesize_once("fake_b", 1.0)
    again = await _synthesize_once("fake_a", 1.0)
    assert (first.pcm != other_voice.pcm, first.pcm == again.pcm) == (True, True)


async def test_speed_shortens_words():
    normal = await _synthesize_once("fake_a", 1.0)
    fast = await _synthesize_once("fake_a", 2.0)
    assert (normal.words[0][2], fast.words[0][2]) == (8000, 4000)


async def test_unknown_voice_raises():
    with pytest.raises(ValueError):
        await _synthesize_once("nope", 1.0)


async def test_text_spans_are_relative_to_element_start():
    result = await _synthesize_once("fake_a", 1.0)
    spans = element_spans(_make_segment(), result)
    assert [(span.word_index, span.start_sample) for span in spans] == [
        (0, 0),
        (1, 8000),
        (2, 16000),
    ]


async def test_formula_yields_single_whole_element_span():
    segment = _make_segment(element_type=ElementType.FORMULA)
    (result,) = [r async for r in FakeProvider().synthesize([segment], "fake_a", 1.0)]
    (span,) = element_spans(segment, result)
    assert (span.word_index, span.start_sample, span.end_sample) == (
        None,
        0,
        len(result.pcm) // 2,
    )


def test_overlapping_and_empty_word_timings_are_clamped():
    result = AudioSegmentResult(
        "a", bytes(2 * 100), [(0, 0, 60), (1, 40, 40), (2, 50, 200)]
    )
    spans = element_spans(_make_segment(), result)
    assert [
        (span.word_index, span.start_sample, span.end_sample) for span in spans
    ] == [
        (0, 0, 60),
        (2, 60, 100),
    ]


async def test_render_element_fails_on_empty_audio():
    with pytest.raises(RenderError):
        await render_element(_SilentProvider(), _make_segment(), "fake_a", 1.0)


def test_wav_container_is_valid_24khz_mono():
    wav = pcm_to_wav(bytes(2 * 480))
    with wave.open(io.BytesIO(wav)) as reader:
        assert (
            reader.getnchannels(),
            reader.getsampwidth(),
            reader.getframerate(),
        ) == (
            1,
            2,
            24000,
        )
        assert reader.getnframes() == 480


def test_registry_caches_and_rejects_unknown():
    assert get_provider("fake") is get_provider("fake")
    with pytest.raises(ValueError):
        get_provider("nope")


def test_fake_is_always_available_and_unknown_is_not():
    assert (provider_available("fake"), provider_available("nope")) == (True, False)


@pytest.mark.kokoro
def test_kokoro_real():
    (result,) = asyncio.run(_synthesize_kokoro())
    assert len(result.pcm) > 24000 and len(result.words) == 3
