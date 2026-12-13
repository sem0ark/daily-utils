import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

_PROVIDER_NAMES = ("fake", "kokoro")
_DEFAULT_ALLOWED_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
INGEST_MODES = ("native", "mlx", "hybrid")
OCR_INGEST_MODES = ("mlx", "hybrid")  # modes that run the OCR model


def _split_origins(raw_origins: str) -> list[str]:
    return [origin.strip() for origin in raw_origins.split(",") if origin.strip()]


def _first_environment_value(*names: str) -> str | None:
    """The first of the variables that is set: ``AZURE_OPENAI_*`` wins over ``AI_API_*``."""
    return next((v for v in map(_optional_environment_value, names) if v), None)


def _optional_environment_value(environment_name: str) -> str | None:
    value = os.environ.get(environment_name, "").strip()
    return value or None


def _ingest_mode(ingest_mode_value: str) -> str:
    mode = ingest_mode_value.strip().lower()
    if mode not in INGEST_MODES:
        raise ValueError(
            f"INGEST_MODE must be one of {', '.join(INGEST_MODES)} (got {ingest_mode_value!r})"
        )
    return mode


def _tts_provider(provider_value: str) -> str:
    provider_name = provider_value.strip().lower()
    if provider_name not in _PROVIDER_NAMES:
        raise ValueError(
            f"TTS_PROVIDER must be one of {', '.join(_PROVIDER_NAMES)} (got {provider_value!r})"
        )
    return provider_name


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8890
    tts_provider: str = "kokoro"
    tts_cache_ttl_seconds: float = 24 * 3600.0
    tts_cache_max_bytes: int = 500 * 1024**2
    data_dir: Path = Path("data")
    allowed_origins: list[str] = field(
        default_factory=lambda: _split_origins(_DEFAULT_ALLOWED_ORIGINS)
    )
    max_file_size: int = 400 * 1024 * 1024
    ingest_mode: str = "hybrid"
    azure_endpoint: str | None = None
    azure_api_key: str | None = None
    azure_deployment: str | None = None
    azure_api_version: str | None = None

    @classmethod
    def from_env(cls) -> Self:
        env = os.environ

        defaults = cls()
        return cls(
            host=env.get("PDFAR_HOST", defaults.host),
            port=int(env.get("PDFAR_PORT", defaults.port)),
            tts_provider=_tts_provider(env.get("TTS_PROVIDER", defaults.tts_provider)),
            tts_cache_ttl_seconds=float(
                env.get("PDFAR_TTS_CACHE_TTL", defaults.tts_cache_ttl_seconds)
            ),
            tts_cache_max_bytes=int(
                float(
                    env.get(
                        "PDFAR_TTS_CACHE_MAX_MB", defaults.tts_cache_max_bytes / 1024**2
                    )
                )
                * 1024**2
            ),
            data_dir=Path(env.get("PDFAR_DATA_DIR", str(defaults.data_dir))),
            allowed_origins=_split_origins(
                env.get("PDFAR_ALLOWED_ORIGINS", _DEFAULT_ALLOWED_ORIGINS)
            ),
            max_file_size=int(env.get("PDFAR_MAX_FILE_SIZE", defaults.max_file_size)),
            ingest_mode=_ingest_mode(env.get("INGEST_MODE", defaults.ingest_mode)),
            azure_endpoint=_first_environment_value(
                "AZURE_OPENAI_ENDPOINT", "AI_API_URL"
            ),
            azure_api_key=_first_environment_value(
                "AZURE_OPENAI_API_KEY", "AI_API_KEY"
            ),
            azure_deployment=_first_environment_value(
                "AZURE_OPENAI_DEPLOYMENT", "AI_MODEL_NAME"
            )
            or (
                "gpt-6-luna-2026-09-22"
                if _optional_environment_value("AI_API_URL")
                else None
            ),
            azure_api_version=_first_environment_value(
                "AZURE_OPENAI_API_VERSION", "AI_API_VERSION"
            ),
        )

    @property
    def formulas_configured(self) -> bool:
        """Azure OpenAI is usable for formula speech (version is optional)."""
        return bool(
            self.azure_endpoint and self.azure_api_key and self.azure_deployment
        )

    @property
    def formula_cache_path(self) -> Path:
        return self.data_dir / "formula-cache.jsonl"

    @property
    def tts_cache_dir(self) -> Path:
        return self.data_dir / "tts-cache"

    def worker_command(self, document_dir: Path, pages: str | None = None) -> list[str]:
        return [
            sys.executable,
            "-m",
            "backend.audioreader.ingest.worker",
            "--document-dir",
            str(document_dir),
            "--mode",
            self.ingest_mode,
            "--password-stdin",
            "--formula-cache",
            str(self.formula_cache_path),
            *(["--pages", pages] if pages else []),
        ]
