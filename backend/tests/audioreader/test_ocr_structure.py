import json
from pathlib import Path

import pymupdf
import pytest
from backend.audioreader.contracts import Manifest
from backend.audioreader.ingest import align, finalize, native, ocr, pdf

DATA = Path(__file__).parent / "testdata"


def _blocks(name: str) -> list[dict]:
    return ocr.parse_grounding((DATA / name).read_text(encoding="utf-8"))


def test_recorded_page_parses_to_typed_blocks():
    blocks = _blocks("ocr_page_table.raw.txt")
    types = [b["type"] for b in blocks]
    assert types[0] == "header" and "table" in types and "text" in types
    table = next(b for b in blocks if b["type"] == "table")
    assert "<table>" in table["text"]
    for b in blocks:
        x0, y0, x1, y1 = b["bbox"]
        assert 0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000
    # reading order: top to bottom for a single column page
    ys = [b["bbox"][1] for b in blocks]
    assert ys == sorted(ys)


def test_recorded_page_aligned_to_native_words_and_valid_manifest(tmp_path: Path):
    blocks = _blocks("ocr_page_table.raw.txt")
    drafts = align.align_page(blocks, [])
    kinds = [d["type"] for d in drafts]
    assert "table" in kinds
    table = next(d for d in drafts if d["type"] == "table")
    assert table["words"] == []
    assert table["spoken_text"].startswith("Credential, Harbor Pilot")
    assert "Exam code, HPF-1." in table["spoken_text"]
    m = finalize.assemble_manifest("d", "t", [(612, 792)], [drafts])
    finalize.check_invariants(m)
    Manifest.model_validate(m.model_dump())


def test_text_blocks_get_native_words_when_text_layer_matches():
    words = [
        {
            "text": t,
            "bbox": [100 + 40 * i, 100, 130 + 40 * i, 120],
            "block": 0,
            "line": 0,
            "word": i,
        }
        for i, t in enumerate(["Exam", "code", "is", "HPF-1"])
    ]
    blk = [
        {"type": "text", "bbox": [90, 90, 400, 130], "text": "**Exam** code is HPF-1"}
    ]
    (d,) = align.align_page(blk, words)
    assert [w["text"] for w in d["words"]] == ["Exam", "code", "is", "HPF-1"]
    assert d["spoken_text"] == "Exam code is HPF-1"


def test_trivial_math_wrapping_is_unwrapped_but_real_math_kept():
    assert (
        align.strip_markdown(r"user ( \( ~/ \) .claude/CLAUDE.md)")
        == "user ( ~/ .claude/CLAUDE.md)"
    )
    assert "$x^2$" in align.strip_markdown("value $x^2$ here")
    # a block with only decorative math symbols still aligns with native words
    words = [
        {
            "text": t,
            "bbox": [100 + 40 * i, 100, 130 + 40 * i, 120],
            "block": 0,
            "line": 0,
            "word": i,
        }
        for i, t in enumerate(
            [
                "the",
                "user",
                "level",
                "file",
                "lives",
                "at",
                "(~/.claude/CLAUDE.md)",
                "for",
                "you",
            ]
        )
    ]
    blk = [
        {
            "type": "text",
            "bbox": [90, 90, 600, 130],
            "text": r"the user level file lives at ( \( ~/ \) .claude/CLAUDE.md) for you",
        }
    ]
    (d,) = align.align_page(blk, words)
    assert d["words"]


def test_run_in_labels_are_not_headings_but_real_headings_are():
    blocks = [
        {"type": "header", "bbox": [80, 100, 300, 120], "text": "Knowledge of:"},
        {
            "type": "header",
            "bbox": [80, 200, 600, 230],
            "text": "## 3. Course Details at a Glance",
        },
    ]
    a, b = align.align_page(blocks, [])
    assert a["type"] == "text" and b["type"] == "header"


def _page(header: str, body: str, number: int) -> list[dict]:
    return [
        {"type": "header", "bbox": [80, 40, 360, 66], "text": header},
        {"type": "text", "bbox": [80, 200, 900, 300], "text": body},
        {"type": "text", "bbox": [480, 950, 520, 975], "text": str(number)},
    ]


def test_running_headers_and_page_numbers_dropped_across_pages():
    pages = [_page("Harbor Handbook", f"Body {i}.", i + 1) for i in range(5)]
    cleaned = align.drop_furniture(pages)
    assert all([b["text"] for b in p] == [f"Body {i}."] for i, p in enumerate(cleaned))
    # a unique title near the top of a short document is kept
    one = align.drop_furniture([_page("Real Title", "Body", 1)])
    assert any(b["text"] == "Real Title" for b in one[0])


def test_ocr_failure_page_falls_back_to_native():
    anchors_page = {
        "words": [
            {
                "text": f"w{i}",
                "bbox": [100 + i, 100, 110 + i, 110],
                "block": 0,
                "line": 0,
                "word": i,
            }
            for i in range(30)
        ]
    }
    fallback = [
        [
            {
                "type": "text",
                "bbox": [100, 100, 200, 110],
                "text": "native",
                "spoken_text": "native",
                "words": [],
            }
        ]
    ] * 3
    pages = [
        None,
        [{"type": "text", "bbox": [0, 0, 1000, 1000], "text": "hello world"}],
        [],
    ]
    drafts, failed = align.align_document(pages, [anchors_page] * 3, fallback)
    assert failed == [0, 2]
    assert drafts[0][0]["spoken_text"] == "native"
    assert drafts[1][0]["spoken_text"] == "hello world"
    assert drafts[2][0]["spoken_text"] == "native"


class _FlakyEngine:
    model_id = "fake"

    def __init__(self, raws: list[str | Exception]):
        self.raws, self.closed = raws, False

    def page_to_raw(self, _png: Path) -> str:
        r = self.raws.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def close(self) -> None:
        self.closed = True


def test_run_ocr_isolates_page_failures_and_writes_raw(tmp_path: Path, monkeypatch):
    good = "<|ref|>text<|/ref|><|det|>[[10, 10, 500, 50]]<|/det|>\nHello there"
    eng = _FlakyEngine([good, RuntimeError("boom"), "plain answer without tags", good])
    res = ocr.run_ocr([Path("p")] * 4, tmp_path, engine=eng)  # type: ignore[arg-type]
    assert eng.closed
    assert res[0][0]["text"] == "Hello there" and res[1] is None
    assert res[2][0]["bbox"] == [
        0.0,
        0.0,
        1000,
        1000,
    ]  # untagged answer becomes one text block
    assert (tmp_path / "001.raw.txt").read_text() == good
    assert json.loads((tmp_path / "002.json").read_text()) == {"blocks": []}
    # reuse: cached pages never reach the engine
    monkeypatch.setenv("PDFAR_OCR_REUSE", "1")
    eng2 = _FlakyEngine([RuntimeError("must not be called")])
    res2 = ocr.run_ocr([Path("p")] * 1, tmp_path, engine=eng2)  # type: ignore[arg-type]
    assert res2[0][0]["text"] == "Hello there"


def test_xy_cut_orders_two_columns_left_then_right():
    raw = (
        "<|ref|>text<|/ref|><|det|>[[520, 100, 900, 400]]<|/det|>\nright top\n\n"
        "<|ref|>text<|/ref|><|det|>[[80, 100, 480, 400]]<|/det|>\nleft top\n\n"
        "<|ref|>text<|/ref|><|det|>[[80, 450, 480, 800]]<|/det|>\nleft bottom\n\n"
        "<|ref|>text<|/ref|><|det|>[[520, 450, 900, 800]]<|/det|>\nright bottom\n"
    )
    assert [b["text"] for b in ocr.parse_grounding(raw)] == [
        "left top", "left bottom", "right top", "right bottom",
    ]  # fmt: skip


def test_prepare_model_dir_strips_remote_code(tmp_path: Path, monkeypatch):
    pytest.importorskip("huggingface_hub")  # optional uv group: mlx
    src = tmp_path / "snap"
    src.mkdir()
    (src / "config.json").write_text(
        json.dumps({"model_type": "deepseekocr_2", "auto_map": {"AutoConfig": "x.Y"}})
    )
    (src / "processor_config.json").write_text(
        json.dumps({"processor_class": "DeepseekVLV2Processor"})
    )
    (src / "model.safetensors").write_bytes(b"w")
    (src / "modeling_x.py").write_text("raise SystemExit")
    monkeypatch.setenv("PDFAR_MODEL_CACHE", str(tmp_path / "cache"))
    dst = Path(ocr.prepare_model_dir(str(src)))
    assert "auto_map" not in json.loads((dst / "config.json").read_text())
    assert (
        json.loads((dst / "processor_config.json").read_text())["processor_class"]
        == "DeepseekOCR2Processor"
    )
    assert (dst / "model.safetensors").is_symlink() and not (
        dst / "modeling_x.py"
    ).exists()


# --- native tables -------------------------------------------------------------------------


def _table_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text(
        (60, 80),
        "Intro paragraph before the table, written as normal prose text.",
        fontsize=10,
    )
    rows = [
        ("Credential", "Harbor Pilot"),
        ("Exam code", "HPF-1"),
        ("Item format", "Multiple-choice items; each item states how"),
    ]
    y = 120
    for k, v in rows:
        page.insert_text((60, y), k, fontsize=10)
        page.insert_text((220, y), v, fontsize=10)
        y += 22
    page.insert_text(
        (220, y - 10), "many responses to select", fontsize=10
    )  # wrapped cell line
    page.insert_text(
        (60, y + 40),
        "Closing paragraph after the table, written as normal prose text.",
        fontsize=10,
    )
    doc.save(path)
    return path


def test_native_detects_borderless_table_with_wrapped_cell(tmp_path: Path):
    p = _table_pdf(tmp_path / "t.pdf")
    doc = pymupdf.open(p)
    anchors = pdf.extract_anchors(doc)
    drafts = native.build_drafts(anchors)[0]
    kinds = [d["type"] for d in drafts]
    assert kinds == ["text", "table", "text"], kinds
    table = drafts[1]
    assert table["words"] == []
    assert table["spoken_text"].startswith(
        "Credential, Harbor Pilot. Exam code, HPF-1."
    )
    assert "states how many responses to select" in table["spoken_text"]
    assert drafts[2]["spoken_text"].startswith("Closing paragraph")


def test_native_prose_columns_are_not_tables(tmp_path: Path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    left = "Left column prose that keeps going for quite a few words so that it is clearly prose text."
    right = "Right column prose that also keeps going for quite a few words so that it is prose text."
    page.insert_textbox(pymupdf.Rect(40, 60, 280, 400), left * 3, fontsize=10)
    page.insert_textbox(pymupdf.Rect(310, 60, 555, 400), right * 3, fontsize=10)
    p = tmp_path / "c.pdf"
    doc.save(p)
    anchors = pdf.extract_anchors(pymupdf.open(p))
    assert all(d["type"] != "table" for d in native.build_drafts(anchors)[0])
