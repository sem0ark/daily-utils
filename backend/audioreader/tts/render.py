from dataclasses import dataclass

from backend.audioreader.contracts import ElementType, Segment, Span
from backend.audioreader.tts.provider import AudioSegmentResult, SpeechStreamProvider

_WHOLE_ELEMENT_TYPES = (ElementType.FORMULA, ElementType.TABLE)


class RenderError(RuntimeError):
    pass


@dataclass(frozen=True)
class RenderedElement:
    pcm: bytes
    spans: list[Span]


def element_spans(segment: Segment, result: AudioSegmentResult) -> list[Span]:
    length = len(result.pcm) // 2
    if length == 0:
        return []
    if segment.type in _WHOLE_ELEMENT_TYPES:
        return [
            Span(
                element_id=segment.element_id,
                word_index=None,
                start_sample=0,
                end_sample=length,
            )
        ]
    spans: list[Span] = []
    cursor = 0
    for word_index, start, end in sorted(result.words, key=lambda word: word[1]):
        start, end = max(start, cursor), min(end, length)
        if end <= start:
            continue
        spans.append(
            Span(
                element_id=segment.element_id,
                word_index=word_index,
                start_sample=start,
                end_sample=end,
            )
        )
        cursor = end
    return spans


async def render_element(
    provider: SpeechStreamProvider, segment: Segment, voice: str, speed: float
) -> RenderedElement:
    results = [result async for result in provider.synthesize([segment], voice, speed)]
    if not results or not results[0].pcm:
        raise RenderError("speech provider returned no audio")
    return RenderedElement(results[0].pcm, element_spans(segment, results[0]))
