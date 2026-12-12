import os
from pathlib import Path

import pytest
from backend.audioreader.contracts import ElementType, Span
from backend.audioreader.tts.cache import AudioCache, cache_key

_HOUR = 3600.0


def _key_for(**overrides: object) -> str:
    arguments = {
        "provider_name": "fake",
        "voice": "fake_a",
        "speed": 1.0,
        "element_type": ElementType.TEXT,
        "spoken_text": "hello world",
        **overrides,
    }
    return cache_key(**arguments)


def _make_cache(
    temporary_path: Path,
    time_to_live_seconds: float = _HOUR,
    maximum_bytes: int = 10**9,
) -> AudioCache:
    return AudioCache(temporary_path / "cache", time_to_live_seconds, maximum_bytes)


def _make_span() -> Span:
    return Span(element_id="a", word_index=0, start_sample=0, end_sample=50)


def test_key_is_stable() -> None:
    assert _key_for() == _key_for()


@pytest.mark.parametrize(
    "override",
    [
        {"voice": "fake_b"},
        {"speed": 1.25},
        {"spoken_text": "hello there"},
        {"element_type": ElementType.FORMULA},
        {"provider_name": "kokoro"},
    ],
)
def test_key_changes_with_every_input(override: dict[str, object]) -> None:
    assert _key_for(**override) != _key_for()


def test_speed_is_rounded_to_hundredths() -> None:
    assert _key_for(speed=1.0) == _key_for(speed=1.001)


def test_store_then_load_survives_a_new_cache_instance(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path)
    cache.store("k", bytes(200), [_make_span()])
    reloaded = _make_cache(tmp_path).load("k")
    assert reloaded is not None
    assert (reloaded.duration_samples, reloaded.spans) == (100, [_make_span()])


def test_load_missing_is_none(tmp_path: Path) -> None:
    assert _make_cache(tmp_path).load("absent") is None


def test_entry_without_wav_is_a_miss(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path)
    cache.store("k", bytes(200), [])
    cache.audio_path("k").unlink()
    assert _make_cache(tmp_path).load("k") is None


def test_corrupt_meta_is_a_miss(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path)
    cache.store("k", bytes(200), [])
    (cache.root / "k.json").write_text("{broken")
    assert _make_cache(tmp_path).load("k") is None


def test_sweep_removes_expired_entries(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path, time_to_live_seconds=_HOUR)
    cache.store("old", bytes(200), [])
    removed = cache.sweep(
        set(), now=cache.audio_path("old").stat().st_mtime + 2 * _HOUR
    )
    assert (removed, cache.load("old")) == (1, None)


def test_sweep_keeps_pinned_expired_entries(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path, time_to_live_seconds=_HOUR)
    cache.store("pinned", bytes(200), [])
    removed = cache.sweep(
        {"pinned"}, now=cache.audio_path("pinned").stat().st_mtime + 2 * _HOUR
    )
    assert (removed, cache.load("pinned") is not None) == (0, True)


def test_sweep_enforces_byte_budget_dropping_oldest_first(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path, maximum_bytes=1500)
    for item_index, cache_name in enumerate(["first", "second", "third"]):
        cache.store(cache_name, bytes(1000), [])
        for cache_path in (
            cache.audio_path(cache_name),
            cache.root / f"{cache_name}.json",
        ):
            os.utime(cache_path, (1000 + item_index, 1000 + item_index))
    cache.sweep(set(), now=1005)
    assert [cache.load(name) is not None for name in ("first", "second", "third")] == [
        False,
        False,
        True,
    ]


def test_sweep_deletes_stale_temporary_files(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path)
    leftover = cache.root / "x.wav.tmp"
    leftover.write_bytes(b"partial")
    cache.sweep(set())
    assert not leftover.exists()
