import asyncio
import math
from array import array
from collections.abc import AsyncIterator

from backend.audioreader.contracts import SAMPLE_RATE, Segment, Voice
from backend.audioreader.tts.provider import AudioSegmentResult

_PITCH = {"fake_a": 220.0, "fake_b": 330.0}
_WORD_SAMPLES = SAMPLE_RATE // 3  # 3 words/s at speed 1
_PAUSE_SAMPLES = SAMPLE_RATE * 150 // 1000


class FakeProvider:
    sample_rate = SAMPLE_RATE

    def voices(self) -> list[Voice]:
        return [
            Voice(
                id=voice_id,
                label=voice_id.replace("_", " ").title(),
                lang="en-US",
            )
            for voice_id in _PITCH
        ]

    async def synthesize(
        self, segments: list[Segment], voice: str, speed: float
    ) -> AsyncIterator[AudioSegmentResult]:
        if voice not in _PITCH:
            raise ValueError(f"unknown voice {voice!r}")
        word_sample_count = max(1, round(_WORD_SAMPLES / speed))
        frequency_hertz = _PITCH[voice]
        tone = array(
            "h",
            (
                int(
                    8000
                    * math.sin(
                        2 * math.pi * frequency_hertz * sample_index / SAMPLE_RATE
                    )
                )
                for sample_index in range(word_sample_count)
            ),
        )
        for segment in segments:
            await asyncio.sleep(0)  # cooperative: lets cancellation/progress through
            word_count = len(segment.spoken_text.split())
            pcm = (tone * word_count).tobytes() + bytes(_PAUSE_SAMPLES * 2)
            yield AudioSegmentResult(
                segment.element_id,
                pcm,
                [
                    (
                        word_index,
                        word_index * word_sample_count,
                        (word_index + 1) * word_sample_count,
                    )
                    for word_index in range(word_count)
                ],
            )
