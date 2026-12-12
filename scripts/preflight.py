import argparse
import importlib.util
import os
import sys
import time

import httpx

from backend.audioreader.llm.client import create_http_client, list_model_ids
from backend.audioreader.llm.errors import LlmConfigurationError, LlmError
from backend.audioreader.llm.settings import LlmSettings

OK = "ok  "
WARN = "warn"
FAIL = "FAIL"


def report(level: str, message: str) -> None:
    print(f"[{level}] {message}")


def check_llm(live: bool) -> str:
    try:
        settings = LlmSettings.from_env()
    except LlmConfigurationError as error:
        report(
            WARN, f"LLM not configured: {error}. Set them in .env (see .env.example)"
        )
        return WARN
    report(
        OK,
        f"LLM config: url={settings.api_url} key=set ({len(settings.api_key)} chars) "
        f"model={settings.model} effort={settings.reasoning_effort}",
    )
    if not live:
        return OK
    started = time.perf_counter()
    try:
        with create_http_client(settings) as http_client:
            model_ids = list_model_ids(settings, http_client)
    except (httpx.HTTPError, LlmError) as error:
        report(FAIL, f"LLM models request failed: {type(error).__name__}")
        return FAIL
    elapsed = time.perf_counter() - started
    if settings.model not in model_ids:
        report(
            FAIL, f"model {settings.model} not offered ({len(model_ids)} models listed)"
        )
        return FAIL
    report(
        OK,
        f"LLM reachable: {len(model_ids)} models, {settings.model} present, {elapsed:.2f}s",
    )
    return OK


def check_module(label: str, module_name: str, required: bool) -> str:
    if importlib.util.find_spec(module_name) is not None:
        report(OK, f"{label}: {module_name} importable")
        return OK
    level = FAIL if required else WARN
    report(level, f"{label}: {module_name} missing (install the matching uv group)")
    return level


def check_runtime() -> list[str]:
    ingest_mode = os.environ.get("INGEST_MODE", "hybrid")
    tts_provider = os.environ.get("TTS_PROVIDER", "kokoro")
    report(OK, f"ingest mode={ingest_mode}, tts provider={tts_provider}")
    results = []
    if ingest_mode in ("mlx", "hybrid"):
        results.append(check_module("OCR", "mlx_vlm", required=True))
    if tts_provider == "kokoro":
        results.append(check_module("TTS", "mlx_audio", required=True))
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live", action="store_true", help="call the LLM models endpoint"
    )
    parser.add_argument(
        "--require-llm", action="store_true", help="fail when the LLM is not usable"
    )
    arguments = parser.parse_args()
    llm_result = check_llm(arguments.live)
    results = check_runtime()
    if arguments.require_llm and llm_result != OK:
        results.append(FAIL)
    return 1 if FAIL in results else 0


if __name__ == "__main__":
    sys.exit(main())
