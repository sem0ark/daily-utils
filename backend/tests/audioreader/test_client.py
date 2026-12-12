import json

import httpx
import pytest
from backend.audioreader.llm.client import complete_string_list, list_model_ids
from backend.audioreader.llm.errors import (
    LlmAuthenticationError,
    LlmHttpError,
    LlmSchemaViolationError,
    LlmTimeoutError,
)
from backend.audioreader.llm.settings import LlmSettings

SETTINGS = LlmSettings(
    api_url="https://llm.test", api_key="test-key", retry_base_delay_seconds=0.0
)


def _chat_response(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _complete(handler, expected_length: int | None = None):
    return complete_string_list(
        SETTINGS,
        _client(handler),
        "system",
        [{"role": "user", "content": "go"}],
        expected_length,
    )


def test_list_model_ids_returns_ids() -> None:
    client = _client(
        lambda request: httpx.Response(200, json={"data": [{"id": "a"}, {"id": "b"}]})
    )

    assert list_model_ids(SETTINGS, client) == ["a", "b"]


def test_complete_returns_items_and_sends_expected_request() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _chat_response(json.dumps({"items": ["x", "y"]}))

    completion = _complete(handler, expected_length=2)
    body = json.loads(requests[0].content)

    assert completion.items == ["x", "y"]
    assert completion.attempt_count == 1
    assert body["reasoning_effort"] == "low"
    assert body["messages"][0] == {"role": "system", "content": "system"}
    assert "/deployments/gpt-6-luna-2026-09-22/chat/completions" in str(requests[0].url)


@pytest.mark.parametrize(
    "content",
    ["not json", '{"other": []}', '{"items": [1, 2]}', '{"items": "text"}'],
)
def test_complete_rejects_schema_violations(content: str) -> None:
    with pytest.raises(LlmSchemaViolationError):
        _complete(lambda request: _chat_response(content))


def test_complete_rejects_wrong_length() -> None:
    with pytest.raises(LlmSchemaViolationError):
        _complete(lambda request: _chat_response('{"items": ["a"]}'), expected_length=2)


@pytest.mark.parametrize("status_code", [401, 403])
def test_authentication_failure_is_not_retried(status_code: int) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(status_code)

    with pytest.raises(LlmAuthenticationError):
        _complete(handler)
    assert len(calls) == 1


def test_retries_rate_limit_then_succeeds() -> None:
    responses = [
        httpx.Response(429),
        httpx.Response(503),
        _chat_response('{"items": ["ok"]}'),
    ]

    completion = _complete(lambda request: responses.pop(0))

    assert completion.items == ["ok"]
    assert completion.attempt_count == 3


def test_retries_are_bounded() -> None:
    with pytest.raises(LlmHttpError) as error_info:
        _complete(lambda request: httpx.Response(500))

    assert error_info.value.status_code == 500


def test_client_error_is_not_retried() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, text="bad")

    with pytest.raises(LlmHttpError):
        _complete(handler)
    assert len(calls) == 1


def test_timeout_is_typed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(LlmTimeoutError):
        _complete(handler)
