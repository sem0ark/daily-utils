import asyncio
import logging
import os
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from backend.audioreader.contracts import SAMPLE_RATE, Segment, Voice
from backend.audioreader.tts.provider import AudioSegmentResult

_log = logging.getLogger("pdfar.tts.kokoro")

_MODEL_ID = os.environ.get("PDFAR_KOKORO_MODEL", "mlx-community/Kokoro-82M-bf16")
_PAUSE_SAMPLES = SAMPLE_RATE * 150 // 1000  # gap after every segment
_VOICES = {
    "af_heart": "Heart (US, F)",
    "af_bella": "Bella (US, F)",
    "af_nicole": "Nicole (US, F)",
    "af_sarah": "Sarah (US, F)",
    "am_adam": "Adam (US, M)",
    "am_michael": "Michael (US, M)",
    "bf_emma": "Emma (UK, F)",
    "bf_isabella": "Isabella (UK, F)",
    "bm_george": "George (UK, M)",
    "bm_lewis": "Lewis (UK, M)",
}
_warned_fallback = False


def _word_timings(
    tokens: list[Any], text: str, total_samples: int
) -> list[tuple[int, int, int]] | None:
    words: list[list[float]] = []
    new_word = True
    for token in tokens:
        if new_word:
            words.append([])
        if token.start_ts is not None and token.end_ts is not None:
            words[-1] += [token.start_ts, token.end_ts]
        new_word = bool(token.whitespace)
    if len(words) != len(text.split()) or not any(words):
        return None
    timings, previous_end = [], 0
    for word_index, word in enumerate(words):
        start_sample, end_sample = (
            (int(word[0] * SAMPLE_RATE), int(word[-1] * SAMPLE_RATE))
            if word
            else (previous_end, previous_end)
        )
        start_sample, end_sample = (
            min(max(start_sample, previous_end), total_samples),
            min(max(end_sample, previous_end), total_samples),
        )
        timings.append((word_index, start_sample, end_sample))
        previous_end = end_sample
    return timings


def _proportional_timings(text: str, total_samples: int) -> list[tuple[int, int, int]]:
    global _warned_fallback
    if not _warned_fallback:
        _warned_fallback = True
        _log.warning(
            "Kokoro token timestamps unavailable; using character-proportional word timings"
        )
    words = text.split()
    character_count = sum(len(word) for word in words) or 1
    timings, position = [], 0
    for word_index, word in enumerate(words):
        end_position = position + total_samples * len(word) // character_count
        timings.append((word_index, position, end_position))
        position = end_position
    return timings


class KokoroProvider:
    sample_rate = SAMPLE_RATE

    def __init__(self) -> None:
        self._model = None
        self._pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="kokoro"
        )  # MLX model: one thread

    def voices(self) -> list[Voice]:
        return [
            Voice(
                id=voice_id,
                label=label,
                lang="en-GB" if voice_id[0] == "b" else "en-US",
            )
            for voice_id, label in _VOICES.items()
        ]

    def _load(self) -> Any:
        if self._model is None:
            from mlx_audio.tts.utils import load  # lazy: optional uv group

            _log.info("loading %s", _MODEL_ID)
            self._model = load(_MODEL_ID)
        return self._model

    def _synth(self, segment: Segment, voice: str, speed: float) -> AudioSegmentResult:
        import numpy as np  # lazy: optional uv group

        model = self._load()
        text = segment.spoken_text.strip()
        if not text:
            return AudioSegmentResult(segment.element_id, b"", [])
        pipeline = model._get_pipeline("b" if voice.startswith("b") else "a")
        parts: list[Any] = []
        tokens: list[Any] = []
        offset = 0
        for result in pipeline(text, voice=voice, speed=speed, split_pattern=None):
            if result.audio is None:
                continue
            audio = np.asarray(result.audio, dtype=np.float32).reshape(-1)
            for token in result.tokens or []:
                if token.start_ts is not None:
                    token.start_ts, token.end_ts = (
                        token.start_ts + offset / model.sample_rate,
                        token.end_ts + offset / model.sample_rate,
                    )
            tokens += result.tokens or []
            parts.append(audio)
            offset += len(audio)
        audio = np.concatenate(parts) if parts else np.zeros(0, np.float32)
        if model.sample_rate != SAMPLE_RATE and len(audio):
            resampled_sample_count = round(len(audio) * SAMPLE_RATE / model.sample_rate)
            audio = np.interp(
                np.linspace(0, len(audio) - 1, resampled_sample_count),
                np.arange(len(audio)),
                audio,
            ).astype(np.float32)
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
        words = _word_timings(tokens, text, len(pcm)) or _proportional_timings(
            text, len(pcm)
        )
        return AudioSegmentResult(
            segment.element_id, pcm.tobytes() + bytes(_PAUSE_SAMPLES * 2), words
        )

    def _guarded_synth(
        self, segment: Segment, voice: str, speed: float
    ) -> AudioSegmentResult:
        try:
            return self._synth(segment, voice, speed)
        except SystemExit as exc:  # e.g. spaCy's model auto-download calling sys.exit
            raise RuntimeError(
                f"Kokoro dependency exited during synthesis ({exc}); is the `tts` uv group synced?"
            ) from exc

    async def synthesize(
        self, segments: list[Segment], voice: str, speed: float
    ) -> AsyncIterator[AudioSegmentResult]:
        if voice not in _VOICES:
            raise ValueError(f"unknown voice {voice!r}")
        loop = asyncio.get_running_loop()
        for segment in segments:
            yield await loop.run_in_executor(
                self._pool, self._guarded_synth, segment, voice, speed
            )
