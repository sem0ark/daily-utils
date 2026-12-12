import json

import httpx
import pytest
from backend.audioreader.llm.formula_speaker import (
    _EXAMPLES,
    MAXIMUM_CONTEXT_WORDS,
    NO_CONTEXT_MARKER,
    SYSTEM_PROMPT,
    build_messages,
    format_context,
    select_context_words,
    speak_formulas,
    split_batches,
)
from backend.audioreader.llm.settings import LlmSettings

SETTINGS = LlmSettings(api_url="https://llm.test", api_key="test-key")


def _numbered_words(prefix: str, count: int) -> str:
    return " ".join(f"{prefix}{'a' * (index % 5 + 1)}" for index in range(count))


def _echo_handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    task = body["messages"][-1]["content"]
    count = int(task.split("Fragments (")[1].split(")")[0])
    items = [f"spoken {number}" for number in range(count)]
    content = json.dumps({"items": items})
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_select_context_words_skips_words_without_letters() -> None:
    paragraphs = ["The value 3.14 is 42 and ^{1} x_i - ok"]

    words = select_context_words(paragraphs)

    assert words == ["The", "value", "is", "and", "x_i", "ok"]


def test_select_context_words_returns_nothing_without_paragraphs() -> None:
    assert select_context_words([]) == []


def test_select_context_words_skips_paragraphs_without_letters() -> None:
    assert select_context_words(["123 456", "---"]) == []


def test_select_context_words_stops_once_minimum_is_reached() -> None:
    paragraphs = [_numbered_words("old", 150), _numbered_words("mid", 60), "near words"]

    words = select_context_words(paragraphs, minimum_words=50, maximum_words=500)

    assert len(words) == 62
    assert words[-2:] == ["near", "words"]


def test_select_context_words_caps_at_maximum_keeping_nearest_words() -> None:
    paragraphs = [_numbered_words("a", 150), _numbered_words("b", 80), "final word"]

    words = select_context_words(paragraphs)

    assert len(words) == MAXIMUM_CONTEXT_WORDS
    assert words[-2:] == ["final", "word"]


def test_select_context_words_takes_nearest_paragraphs_first() -> None:
    paragraphs = ["first paragraph", "second paragraph", "third paragraph"]

    words = select_context_words(paragraphs, minimum_words=3, maximum_words=200)

    assert words == ["second", "paragraph", "third", "paragraph"]


def test_select_context_words_truncates_on_word_boundary() -> None:
    words = select_context_words(["one two three four five"], maximum_words=3)

    assert words == ["three", "four", "five"]


def test_format_context_uses_marker_for_document_start() -> None:
    assert format_context([]) == NO_CONTEXT_MARKER


def test_format_context_uses_marker_when_no_word_has_letters() -> None:
    assert format_context(["1 2 3"]) == NO_CONTEXT_MARKER


def test_build_messages_layout() -> None:
    messages = build_messages(["Prior text here."], ["x_1 = 2", "a  \n b"])

    roles = [message["role"] for message in messages]
    assert roles == ["user", "assistant", "user", "assistant", "user"]
    assert messages[-1]["content"] == (
        "Context:\nPrior text here.\n\nFragments (2):\n1. x_1 = 2\n2. a b"
    )


def test_build_messages_passes_none_marker_at_document_start() -> None:
    messages = build_messages([], ["y"])

    assert messages[-1]["content"].startswith("Context:\nnone\n")


def test_build_messages_examples_are_valid_wrapped_arrays() -> None:
    messages = build_messages([], ["y"])

    first_answer = json.loads(messages[1]["content"])["items"]
    second_answer = json.loads(messages[3]["content"])["items"]
    assert len(first_answer) == len(_EXAMPLES[0][1])
    assert len(second_answer) == len(_EXAMPLES[1][1])


def test_build_messages_example_lengths_match_their_prompts() -> None:
    messages = build_messages([], ["y"])

    assert f"Fragments ({len(_EXAMPLES[0][1])}):" in messages[0]["content"]
    assert f"Fragments ({len(_EXAMPLES[1][1])}):" in messages[2]["content"]


def test_system_prompt_forbids_markup_and_digits() -> None:
    assert "no digits" in SYSTEM_PROMPT
    assert "no LaTeX" in SYSTEM_PROMPT


@pytest.mark.parametrize(
    ("formula_count", "expected_sizes"),
    [
        (0, []),
        (1, [1]),
        (20, [20]),
        (21, [20, 1]),
        (45, [20, 20, 5]),
    ],
)
def test_split_batches_sizes(formula_count: int, expected_sizes: list[int]) -> None:
    formulas = [str(index) for index in range(formula_count)]

    batches = split_batches(formulas)

    assert [len(batch) for batch in batches] == expected_sizes


def test_split_batches_keeps_order() -> None:
    formulas = [str(index) for index in range(25)]

    batches = split_batches(formulas)

    assert [item for batch in batches for item in batch] == formulas


def test_speak_formulas_makes_one_call_per_batch() -> None:
    client = httpx.Client(transport=httpx.MockTransport(_echo_handler))

    speech = speak_formulas(SETTINGS, client, [], [f"f{index}" for index in range(45)])

    assert len(speech.completions) == 3
    assert len(speech.spoken) == 45


def test_speak_formulas_sends_schema_and_system_prompt() -> None:
    seen_bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(request.content))
        return _echo_handler(request)

    client = httpx.Client(transport=httpx.MockTransport(handler))

    speak_formulas(SETTINGS, client, ["Prior words."], ["a", "b"])

    body = seen_bodies[0]
    assert body["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert body["response_format"]["json_schema"]["strict"] is True
    assert len(body["messages"]) == 6
