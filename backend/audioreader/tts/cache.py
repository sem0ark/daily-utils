import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from backend.audioreader.contracts import ElementType, Span
from backend.audioreader.tts.wav import pcm_to_wav

_CACHE_FORMAT_VERSION = 1


def cache_key(
    provider_name: str,
    voice: str,
    speed: float,
    element_type: ElementType,
    spoken_text: str,
) -> str:
    payload = json.dumps(
        [
            _CACHE_FORMAT_VERSION,
            provider_name,
            voice,
            f"{speed:.2f}",
            element_type.value,
            spoken_text,
        ]
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:40]


@dataclass(frozen=True)
class CachedAudio:
    duration_samples: int
    spans: list[Span]


def _write_atomically(path: Path, data: bytes) -> None:
    """Write a cache file by replacing a completed temporary file atomically."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


class AudioCache:
    """Rendered paragraphs as `<key>.wav` + `<key>.json`; the json is written last and marks the entry complete."""

    def __init__(self, root: Path, ttl_seconds: float, max_bytes: int) -> None:
        self.root = root
        self.ttl_seconds = ttl_seconds
        self.max_bytes = max_bytes
        self._entries: dict[str, CachedAudio] = {}
        self.root.mkdir(parents=True, exist_ok=True)

    def audio_path(self, key: str) -> Path:
        return self.root / f"{key}.wav"

    def _meta_path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def load(self, key: str) -> CachedAudio | None:
        entry = self._entries.get(key)
        if entry is not None and self.audio_path(key).exists():
            return entry
        try:
            raw = json.loads(self._meta_path(key).read_text())
            entry = CachedAudio(
                duration_samples=raw["duration_samples"],
                spans=[Span.model_validate(span) for span in raw["spans"]],
            )
        except (OSError, ValueError, KeyError):
            self._entries.pop(key, None)
            return None
        if not self.audio_path(key).exists():
            return None
        self._entries[key] = entry
        return entry

    def store(self, key: str, pcm: bytes, spans: list[Span]) -> CachedAudio:
        entry = CachedAudio(duration_samples=len(pcm) // 2, spans=spans)
        _write_atomically(self.audio_path(key), pcm_to_wav(pcm))
        meta = {
            "duration_samples": entry.duration_samples,
            "spans": [span.model_dump() for span in spans],
        }
        _write_atomically(self._meta_path(key), json.dumps(meta).encode())
        self._entries[key] = entry
        return entry

    def touch(self, key: str) -> None:
        """Marks the entry as recently used so the TTL counts from the last read."""
        for path in (self.audio_path(key), self._meta_path(key)):
            try:
                os.utime(path)
            except OSError:
                pass

    def _remove(self, key: str) -> None:
        self._entries.pop(key, None)
        for path in (self._meta_path(key), self.audio_path(key)):
            path.unlink(missing_ok=True)

    def _entry_sizes(self) -> dict[str, tuple[float, int]]:
        sizes: dict[str, tuple[float, int]] = {}
        for meta in self.root.glob("*.json"):
            wav = self.audio_path(meta.stem)
            try:
                modified = max(meta.stat().st_mtime, wav.stat().st_mtime)
                sizes[meta.stem] = (modified, meta.stat().st_size + wav.stat().st_size)
            except OSError:
                self._remove(meta.stem)
        return sizes

    def sweep(self, pinned: set[str], now: float | None = None) -> int:
        """Drops expired entries, then oldest entries until under the byte budget; pinned keys survive."""
        current = time.time() if now is None else now
        for leftover in self.root.glob("*.tmp"):
            leftover.unlink(missing_ok=True)
        sizes = self._entry_sizes()
        removable = sorted(
            (key for key in sizes if key not in pinned), key=lambda key: sizes[key][0]
        )
        total = sum(size for _, size in sizes.values())
        removed = 0
        for key in removable:
            expired = current - sizes[key][0] > self.ttl_seconds
            if not expired and total <= self.max_bytes:
                continue
            self._remove(key)
            total -= sizes[key][1]
            removed += 1
        return removed
