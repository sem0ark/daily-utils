"""Wire contracts shared by the API (REST + TTS requests) and the ingestion worker.

Mirrored by ``frontend/src/modules/contracts``. Golden fixtures in ``contracts/fixtures``
are validated by both sides; change a model and its fixture together. See docs/contracts.md.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = 1
SAMPLE_RATE = 24_000
COORD_MAX = 1000.0

# [x0, y0, x1, y1] in 0..COORD_MAX, origin top-left, y down, relative to the page.
BBox = Annotated[list[float], Field(min_length=4, max_length=4)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- manifest


class ElementType(StrEnum):
    TEXT = "text"
    HEADER = "header"
    TABLE = "table"
    FORMULA = "formula"


class Word(Model):
    text: str
    bbox: BBox


class Element(Model):
    """One readable block. Array order inside the page is reading order."""

    id: str
    type: ElementType
    bbox: BBox
    text: str  # as displayed / original
    spoken_text: str  # what TTS reads; whitespace-split tokens == `words` when words is non-empty
    # empty => only element-level highlight (formulas, tables, failed alignment)
    words: list[Word] = []


class Page(Model):
    index: int  # 0-based
    width_pt: float
    height_pt: float
    elements: list[Element]


class Manifest(Model):
    """The converted pages ``[first_page, end_page)`` of a document (0-based, end exclusive).

    One ingest job produces one manifest. ``page_count`` is the size of the whole document;
    clients merge the manifests of a document's jobs. Element ids are ``p<page>_e<n>`` with a
    1-based page number, so they do not depend on which chunks were converted or in what order.
    """

    schema_version: Literal[1] = SCHEMA_VERSION
    document_id: str
    title: str
    page_count: int
    first_page: int
    end_page: int
    # [width_pt, height_pt] of every page of the document, so a client can lay out
    # pages that no job has converted yet.
    page_sizes: list[Annotated[list[float], Field(min_length=2, max_length=2)]]
    pages: list[Page]


# --------------------------------------------------------------------------- REST


class IngestStage(StrEnum):
    QUEUED = "queued"
    RASTERIZE = "rasterize"
    OCR = "ocr"
    ALIGN = "align"
    FORMULAS = "formulas"
    FINALIZE = "finalize"


class Voice(Model):
    id: str
    label: str
    lang: str


# --------------------------------------------------------------------------- tts requests

TTS_LOOKAHEAD_DEFAULT = 4
TTS_LOOKAHEAD_MAX = 32
TTS_BACKWARD_NEIGHBOURS = 2
TTS_MAX_ELEMENTS = 20_000


class Segment(Model):
    element_id: str
    type: ElementType
    spoken_text: str


class TtsElement(Model):
    """One paragraph to read, taken from the manifest the UI already holds."""

    id: str
    type: ElementType
    spoken_text: str = Field(min_length=1, max_length=20_000)


class TtsRequestCreate(Model):
    """POST /tts/requests. `elements` is the whole document in reading order."""

    document_id: str
    voice: str
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    start_element_id: str
    lookahead: int = Field(default=TTS_LOOKAHEAD_DEFAULT, ge=1, le=TTS_LOOKAHEAD_MAX)
    elements: list[TtsElement] = Field(min_length=1, max_length=TTS_MAX_ELEMENTS)


class TtsPrioritize(Model):
    """PATCH /tts/requests/{id}: the current location moved (jump, or playback advanced)."""

    focus_element_id: str
    lookahead: int | None = Field(default=None, ge=1, le=TTS_LOOKAHEAD_MAX)


class TtsState(StrEnum):
    QUEUED = "queued"
    RENDERING = "rendering"
    READY = "ready"
    FAILED = "failed"


class Span(Model):
    element_id: str
    word_index: (
        int | None
    )  # index into Element.words; null => whole element (formulas, no word boxes)
    start_sample: int  # relative to the start of this element's audio file
    end_sample: int  # exclusive


class TtsElementStatus(Model):
    element_id: str
    status: TtsState
    duration_samples: int | None = None  # set when ready
    spans: list[Span] | None = None  # ready elements inside the prioritized window only
    error: str | None = None  # set when failed


class TtsRequestStatus(Model):
    """Request-level `status` describes the prioritized window (focus, lookahead, backward)."""

    request_id: str
    document_id: str
    voice: str
    speed: float
    sample_rate: int = SAMPLE_RATE
    status: TtsState
    focus_element_id: str
    lookahead: int
    avg_render_seconds: float | None = None  # measured wall time per rendered paragraph
    avg_audio_seconds: float | None = (
        None  # measured audio length per rendered paragraph
    )
    elements: list[TtsElementStatus]
