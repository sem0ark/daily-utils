import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from dotenv import load_dotenv

from backend.audioreader.llm.errors import LlmConfigurationError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_MODEL_NAME = "gpt-6-luna-2026-09-22"
_DEFAULT_API_VERSION = "2024-08-01-preview"


@dataclass(frozen=True)
class LlmSettings:
    api_url: str
    api_key: str = field(repr=False)
    model: str = _DEFAULT_MODEL_NAME
    reasoning_effort: str = "low"
    timeout_seconds: float = 60.0
    api_version: str = _DEFAULT_API_VERSION
    maximum_retry_count: int = 3
    retry_base_delay_seconds: float = 1.0

    @classmethod
    def from_env(cls, dotenv_path: Path = _REPOSITORY_ROOT / ".env") -> Self:
        load_dotenv(dotenv_path, override=False)
        api_url = os.environ.get("AI_API_URL", "").strip().rstrip("/")
        api_key = os.environ.get("AI_API_KEY", "").strip()
        if not api_url or not api_key:
            raise LlmConfigurationError("AI_API_URL and AI_API_KEY must be set")
        return cls(
            api_url=api_url,
            api_key=api_key,
            model=os.environ.get("AI_MODEL_NAME", "").strip() or _DEFAULT_MODEL_NAME,
            reasoning_effort=os.environ.get("AI_REASONING_EFFORT", "").strip() or "low",
            timeout_seconds=float(os.environ.get("AI_TIMEOUT_SECONDS", "60")),
            api_version=os.environ.get("AI_API_VERSION", "").strip()
            or _DEFAULT_API_VERSION,
        )
