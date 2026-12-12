import json
import time
from dataclasses import dataclass

import httpx

from backend.audioreader.llm.errors import (
    LlmAuthenticationError,
    LlmHttpError,
    LlmSchemaViolationError,
    LlmTimeoutError,
)
from backend.audioreader.llm.settings import LlmSettings

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
ITEMS_KEY = "items"
_STRING_LIST_SCHEMA = {
    "type": "object",
    "properties": {ITEMS_KEY: {"type": "array", "items": {"type": "string"}}},
    "required": [ITEMS_KEY],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class StringListCompletion:
    items: list[str]
    latency_seconds: float
    status_code: int
    attempt_count: int


def create_http_client(settings: LlmSettings) -> httpx.Client:
    return httpx.Client(
        headers={"Api-Key": settings.api_key},
        timeout=settings.timeout_seconds,
    )


def _send_with_retry(
    http_client: httpx.Client,
    settings: LlmSettings,
    method: str,
    url: str,
    **request_options,
) -> tuple[httpx.Response, int]:
    """Retries only 429/5xx; timeouts, auth failures and other 4xx fail fast."""
    attempt_count = 0
    while True:
        attempt_count += 1
        try:
            response = http_client.request(method, url, **request_options)
        except httpx.TimeoutException as error:
            raise LlmTimeoutError(f"request timed out: {error}") from error
        if response.status_code in (401, 403):
            raise LlmAuthenticationError(f"HTTP {response.status_code}")
        retryable = response.status_code in _RETRYABLE_STATUS_CODES
        if retryable and attempt_count <= settings.maximum_retry_count:
            time.sleep(settings.retry_base_delay_seconds * 2 ** (attempt_count - 1))
            continue
        if response.status_code >= 400:
            raise LlmHttpError(response.status_code, response.text[:300])
        return response, attempt_count


def list_model_ids(settings: LlmSettings, http_client: httpx.Client) -> list[str]:
    response, _ = _send_with_retry(
        http_client, settings, "GET", f"{settings.api_url}/openai/models"
    )
    return [model["id"] for model in response.json()["data"]]


def _parse_string_list(response: httpx.Response) -> list[str]:
    try:
        content = response.json()["choices"][0]["message"]["content"]
        items = json.loads(content)[ITEMS_KEY]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise LlmSchemaViolationError(f"unparsable response: {error}") from error
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        raise LlmSchemaViolationError("response is not an array of strings")
    return items


def complete_string_list(
    settings: LlmSettings,
    http_client: httpx.Client,
    system_prompt: str,
    messages: list[dict[str, str]],
    expected_length: int | None = None,
) -> StringListCompletion:
    url = (
        f"{settings.api_url}/openai/deployments/{settings.model}/chat/completions"
        f"?api-version={settings.api_version}"
    )
    body = {
        "messages": [{"role": "system", "content": system_prompt}, *messages],
        "reasoning_effort": settings.reasoning_effort,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "string_list",
                "strict": True,
                "schema": _STRING_LIST_SCHEMA,
            },
        },
    }
    started_at = time.perf_counter()
    response, attempt_count = _send_with_retry(
        http_client, settings, "POST", url, json=body
    )
    latency_seconds = time.perf_counter() - started_at
    items = _parse_string_list(response)
    if expected_length is not None and len(items) != expected_length:
        raise LlmSchemaViolationError(
            f"expected {expected_length} items, got {len(items)}"
        )
    return StringListCompletion(
        items, latency_seconds, response.status_code, attempt_count
    )
