import json
from pathlib import Path
from typing import Any

import pytest
from backend.audioreader.contracts import Manifest
from backend.audioreader.ingest import finalize, hybrid, ocr
from backend.audioreader.settings import Settings
from backend.tests.audioreader.test_ingest import PARA1, make_pdf, run_worker

DATA = Path(__file__).parent / "testdata"


def make_words(
    text: str, x0: float = 100.0, y0: float = 100.0, line: int = 0
) -> list[dict[str, Any]]:
    return [
        {
            "text": token,
            "bbox": [x0 + 40 * i, y0, x0 + 40 * i + 30, y0 + 20],
            "block": 0,
            "line": line,
            "word": i,
        }
        for i, token in enumerate(text.split())
    ]


def text_block(text: str, y0: float = 90.0, block_type: str = "text") -> dict[str, Any]:
    return {
        "type": block_type,
        "bbox": [90.0, y0, 900.0, y0 + 40],
        "text": text,
    }


def make_page(words: list[dict[str, Any]]) -> dict[str, Any]:
    return {"index": 0, "width_pt": 612, "height_pt": 792, "words": words}


def test_trivial_math_spans_are_unwrapped():
    assert hybrid.plain_ocr_text(r"Semenov \( ^{1} \) and [2] \( [2] \)") == (
        "Semenov 1 and [2] [2]"
    )
    assert "∈" in hybrid.plain_ocr_text(r"for \( i \in I \) do")
    assert "\\(" in hybrid.plain_ocr_text(r"cost \( f_{lj} \) here")


def test_ligatures_and_soft_hyphens_are_cleaned():
    assert hybrid.clean_native_text("eﬃcient­") == "efficient"


def test_native_words_replace_ocr_text_when_they_confirm_it():
    words = make_words("Exam code is HPF-1")
    block = text_block("**Exam** code is HPF-1")
    draft = hybrid.merge_text_block(block, words, set())
    assert draft["spoken_text"] == "Exam code is HPF-1"
    assert [word["text"] for word in draft["words"]] == ["Exam", "code", "is", "HPF-1"]


def test_citation_math_wrapping_does_not_drop_word_boxes():
    words = make_words("studied in papers [23] and [24].")
    block = text_block(r"studied in papers \( [23] \) and \( [24] \) .")
    draft = hybrid.merge_text_block(block, words, set())
    assert len(draft["words"]) == 6
    assert draft["spoken_text"] == "studied in papers [23] and [24]."


def test_real_math_keeps_ocr_text_without_words_and_claims_the_native_words():
    words = make_words("the cost fij is low")
    block = text_block(r"the cost \( f_{ij} \) is low")
    used: set[int] = set()
    draft = hybrid.merge_text_block(block, words, used)
    assert draft["words"] == [] and "f_{ij}" in draft["spoken_text"]
    assert used == {0, 1, 2, 3, 4}


def test_line_break_hyphenation_is_joined_only_when_ocr_confirms():
    first = make_words("Multi-objective opti-", line=0)
    second = make_words("mization works", y0=112, line=1)
    block = text_block("Multi-objective optimization works")
    draft = hybrid.merge_text_block(block, first + second, set())
    assert draft["spoken_text"] == "Multi-objective optimization works"
    assert len(draft["words"]) == 3
    assert draft["words"][1]["bbox"] == first[1]["bbox"]
    kept = hybrid.merge_hyphenated(first + second, {"works"})
    assert [word["text"] for word in kept][1:3] == ["opti-", "mization"]


def test_native_mismatch_falls_back_to_ocr_text():
    words = make_words("completely different native text here now")
    block = text_block("An unrelated sentence that the model read")
    draft = hybrid.merge_text_block(block, words, set())
    assert draft["words"] == []
    assert draft["spoken_text"] == "An unrelated sentence that the model read"


def test_scanned_page_without_text_layer_uses_ocr_text():
    blocks = ocr.parse_grounding((DATA / "ocr_page_table.raw.txt").read_text())
    drafts, recovered = hybrid.merge_page(blocks, make_page([]))
    assert recovered == 0
    assert drafts and all(draft["words"] == [] for draft in drafts)
    assert "table" in {draft["type"] for draft in drafts}
    manifest = finalize.assemble_manifest("d", "t", [(612, 792)], [drafts])
    finalize.check_invariants(manifest)


def test_unclaimed_native_paragraph_is_recovered_in_reading_order():
    covered = make_words("First paragraph read by the model", y0=100)
    missed = make_words("Second paragraph the model did not report at all", y0=400)
    page = make_page(covered + missed)
    blocks = [text_block("First paragraph read by the model", y0=90)]
    drafts, recovered = hybrid.merge_page(blocks, page)
    assert recovered == 1
    assert [draft["spoken_text"].split()[0] for draft in drafts] == ["First", "Second"]
    assert len(drafts[1]["words"]) == 9


def test_recovered_paragraph_keeps_its_column_in_reading_order():
    left = make_words("Left column paragraph the model read", x0=60, y0=200)
    right_top = make_words(
        "Right column paragraph the model missed entirely", x0=520, y0=200
    )
    right_low = make_words(
        "Right column closing paragraph the model read", x0=520, y0=600
    )
    page = make_page(left + right_top + right_low)

    def block(text: str, x0: float, y0: float) -> dict[str, Any]:
        return {
            "type": "text",
            "bbox": [x0 - 10, y0 - 10, x0 + 400, y0 + 40],
            "text": text,
        }

    blocks = [
        block("Left column paragraph the model read", 60, 200),
        block("Right column closing paragraph the model read", 520, 600),
    ]
    drafts, recovered = hybrid.merge_page(blocks, page)
    assert recovered == 1
    assert [d["spoken_text"].split()[0:2] for d in drafts] == [
        ["Left", "column"],
        ["Right", "column"],
        ["Right", "column"],
    ]
    assert drafts[1]["spoken_text"].startswith("Right column paragraph")


def test_margin_words_are_not_recovered():
    body = make_words("Body text that the model read correctly today", y0=300)
    running = make_words("MOEAs for solving a variant of bi-objective MCLP", y0=60)
    drafts, recovered = hybrid.merge_page(
        [text_block("Body text that the model read correctly today", y0=290)],
        make_page(body + running),
    )
    assert recovered == 0 and len(drafts) == 1


def test_pages_without_ocr_blocks_use_the_native_fallback():
    fallback = [
        [
            {
                "type": "text",
                "bbox": [1, 1, 2, 2],
                "text": "x",
                "spoken_text": "x",
                "words": [],
            }
        ]
    ]
    drafts, stats = hybrid.merge_document([None], [make_page([])], fallback)
    assert drafts == fallback and stats["native_pages"] == [0]


def test_worker_hybrid_mode_with_cached_ocr(tmp_path: Path):
    document = tmp_path / "doc"
    (document / "ocr").mkdir(parents=True)
    make_pdf(document / "source.pdf", pages=1)
    raw = "<|ref|>text<|/ref|><|det|>[[90, 140, 910, 300]]<|/det|>\n" + PARA1
    (document / "ocr" / "001.raw.txt").write_text(raw, encoding="utf-8")
    result = run_worker(document, "hybrid", env={"PDFAR_OCR_REUSE": "1"})
    assert result.returncode == 0, result.stderr
    manifest = Manifest.model_validate_json(
        (document / "parts" / "00000-00001" / "manifest.json").read_text()
    )
    finalize.check_invariants(manifest)
    elements = manifest.pages[0].elements
    assert elements and all(element.words for element in elements)
    meta = json.loads(
        (document / "parts" / "00000-00001" / "ingest_meta.json").read_text()
    )
    assert meta["mode"] == "hybrid" and meta["hybrid"]["with_words"] == len(elements)
    assert meta["hybrid"]["recovered_paragraphs"] == 1 and len(elements) == 2


def test_ingest_mode_is_validated(monkeypatch):
    monkeypatch.setenv("INGEST_MODE", "hybrid")
    assert Settings.from_env().ingest_mode == "hybrid"
    monkeypatch.setenv("INGEST_MODE", "bogus")
    with pytest.raises(ValueError, match="INGEST_MODE"):
        Settings.from_env()
