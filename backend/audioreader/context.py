import functools
from dataclasses import dataclass

from backend.audioreader.settings import Settings
from backend.audioreader.storage import Storage
from backend.audioreader.tts.cache import AudioCache
from backend.audioreader.tts.provider import (
    SpeechStreamProvider,
    get_provider,
    provider_available,
)
from backend.audioreader.tts.scheduler import TtsScheduler


@dataclass
class AudioreaderContext:
    """State shared by the ingest and the TTS processors."""

    settings: Settings
    storage: Storage
    provider: SpeechStreamProvider
    tts_available: bool
    scheduler: TtsScheduler


def create_context(
    settings: Settings | None = None,
    tts_provider: SpeechStreamProvider | None = None,
) -> AudioreaderContext:
    settings = settings or Settings.from_env()
    provider = tts_provider or get_provider(settings.tts_provider)
    cache = AudioCache(
        settings.tts_cache_dir,
        settings.tts_cache_ttl_seconds,
        settings.tts_cache_max_bytes,
    )
    return AudioreaderContext(
        settings=settings,
        storage=Storage(settings.data_dir),
        provider=provider,
        tts_available=tts_provider is not None
        or provider_available(settings.tts_provider),
        scheduler=TtsScheduler(provider, settings.tts_provider, cache),
    )


@functools.cache
def shared_context() -> AudioreaderContext:
    """One context per server process, built from the environment on first use."""
    return create_context()
