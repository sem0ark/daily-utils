import importlib.util
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

from backend.audioreader.contracts import SAMPLE_RATE, Segment, Voice


@dataclass
class AudioSegmentResult:
    """Audio and word timing data produced for one segment."""

    element_id: str
    pcm: bytes  # int16le mono 24 kHz
    words: list[
        tuple[int, int, int]
    ]  # (word_index, start_sample, end_sample) relative to pcm


class SpeechStreamProvider(Protocol):
    sample_rate: int  # 24000

    def voices(self) -> list[Voice]: ...

    def synthesize(
        self, segments: list[Segment], voice: str, speed: float
    ) -> AsyncIterator[AudioSegmentResult]: ...


_instances: dict[str, SpeechStreamProvider] = {}


def _default_provider_name() -> str:
    return os.environ.get("TTS_PROVIDER", "kokoro")


def provider_available(name: str) -> bool:
    if name == "kokoro":
        return importlib.util.find_spec("mlx_audio") is not None
    return name == "fake"


def get_provider(name: str | None = None) -> SpeechStreamProvider:
    provider_name = name or _default_provider_name()
    if provider_name not in _instances:
        if provider_name == "fake":
            from backend.audioreader.tts.fake import FakeProvider

            _instances[provider_name] = FakeProvider()
        elif provider_name == "kokoro":
            # lazy: optional uv group
            from backend.audioreader.tts.kokoro import KokoroProvider

            _instances[provider_name] = KokoroProvider()
        else:
            raise ValueError(
                f"unknown TTS provider {provider_name!r} (expected 'kokoro' or 'fake')"
            )
    return _instances[provider_name]


__all__ = ["SAMPLE_RATE", "AudioSegmentResult", "SpeechStreamProvider", "get_provider"]
