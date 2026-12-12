import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pymupdf
import pytest
from backend.audioreader.contracts import Manifest
from backend.audioreader.ingest import align, finalize, formulas, native, ocr, pdf
from backend.audioreader.ingest.worker import Reporter

REPO = Path(__file__).resolve().parents[3]
PARA1 = (
    "The quick brown fox jumps over the lazy dog while the sun sets slowly behind the hills. "
    "Every evening the farmer walks home along the same narrow path beside the river bank."
)
PARA2 = "A second paragraph begins here and has several words to be read aloud by the engine."


def make_pdf(path: Path, pages: int = 4, with_text: bool = True) -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=595, height=842)
        if with_text:
            page.insert_text((60, 30), "Running Title", fontsize=9)
            page.insert_text((290, 820), f"{i + 1}", fontsize=9)
            page.insert_text((60, 100), f"Chapter {i + 1} Heading", fontsize=20)
            page.insert_textbox(pymupdf.Rect(60, 130, 535, 240), PARA1, fontsize=11)
            page.insert_textbox(pymupdf.Rect(60, 262, 535, 340), PARA2, fontsize=11)
    doc.save(path)
    return path


def run_worker(doc_dir: Path, mode: str = "native", env: dict | None = None, **kw):
    extra = kw.pop("extra_args", [])
    e = {**os.environ, "PYTHONPATH": str(REPO), **(env or {})}
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.audioreader.ingest",
            "--document-dir",
            str(doc_dir),
            "--mode",
            mode,
            *extra,
        ],
        check=False,
        capture_output=True,
        text=True,
        env=e,
        **kw,
    )


@pytest.fixture
def doc_dir(tmp_path: Path) -> Path:
    d = tmp_path / "doc-1"
    d.mkdir()
    make_pdf(d / "source.pdf")
    return d


def part_path(doc_dir: Path, first: int = 0, end: int | None = None) -> Path:
    """The manifest of the job that converted pages [first, end); end defaults to its only part."""
    if end is None:
        (found,) = (doc_dir / "parts").glob(f"{first:05d}-*")
        return found / "manifest.json"
    return finalize.part_dir(doc_dir, first, end) / "manifest.json"


def check_manifest(path: Path) -> Manifest:
    m = Manifest.model_validate_json(path.read_text())
    finalize.check_invariants(m)
    for page in m.pages:
        ids = [e.id for e in page.elements]
        assert ids == [f"p{page.index + 1:04d}_e{n + 1:03d}" for n in range(len(ids))]
    return m


# --------------------------------------------------------------------------- native e2e


def test_native_end_to_end(doc_dir: Path):
    r = run_worker(doc_dir)
    assert r.returncode == 0, r.stderr
    lines = [json.loads(x) for x in r.stdout.splitlines()]  # stdout is JSON lines only
    assert lines[-1] == {"type": "done", "page_count": 4, "pages": [0, 4]}
    prog = [x["progress"] for x in lines if x["type"] == "progress"]
    assert prog == sorted(prog) and prog[-1] == 1.0
    m = check_manifest(part_path(doc_dir))
    assert m.page_count == 4 and m.document_id == "doc-1"
    for p in m.pages:
        kinds = [e.type.value for e in p.elements]
        assert kinds == ["header", "text", "text"], (
            kinds
        )  # running title + page number dropped
        number_word = ["one", "two", "three", "four"][p.index]  # speech normalization
        assert p.elements[0].spoken_text == f"Chapter {number_word} Heading"
        assert p.elements[1].spoken_text.split()[:4] == ["The", "quick", "brown", "fox"]
        assert p.elements[1].spoken_text.endswith(
            "river bank."
        )  # lines merged into a paragraph
        for e in p.elements:
            assert len(e.words) == len(e.spoken_text.split())
    assert not (doc_dir / "pages").exists()  # PNGs are mlx-only
    assert not list(doc_dir.glob("*.tmp"))
    meta = json.loads((part_path(doc_dir).parent / "ingest_meta.json").read_text())
    assert meta["mode"] == "native"


def test_title_from_meta_json(doc_dir: Path):
    (doc_dir / "document.json").write_text(json.dumps({"title": "My Doc"}))
    assert run_worker(doc_dir).returncode == 0
    assert check_manifest(part_path(doc_dir)).title == "My Doc"


def test_no_text_layer_pages_have_no_elements(tmp_path: Path):
    d = tmp_path / "scan"
    d.mkdir()
    make_pdf(d / "source.pdf", pages=2, with_text=False)
    assert run_worker(d).returncode == 0
    m = check_manifest(part_path(d))
    assert [len(p.elements) for p in m.pages] == [0, 0]


def _merged_elements(doc_dir: Path) -> list[tuple]:
    out = []
    for path in sorted((doc_dir / "parts").glob("*/manifest.json")):
        for page in check_manifest(path).pages:
            out += [
                (page.index, e.id, e.type.value, e.spoken_text) for e in page.elements
            ]
    return out


def test_chunked_run_matches_full_run(tmp_path: Path):
    full, chunked = tmp_path / "full", tmp_path / "chunked"
    for d in (full, chunked):
        d.mkdir()
        make_pdf(d / "source.pdf", pages=12)
    assert run_worker(full).returncode == 0
    # page furniture is found by repetition, so chunks need a few pages (the UI keeps >= 10)
    for pages in ("0-4", "4-8", "8-12"):
        r = run_worker(chunked, extra_args=["--pages", pages])
        assert r.returncode == 0, r.stderr
        done = json.loads(r.stdout.splitlines()[-1])
        assert (
            done["pages"] == [int(n) for n in pages.split("-")]
            and done["page_count"] == 12
        )
    assert _merged_elements(chunked) == _merged_elements(full)
    parts = [
        check_manifest(p) for p in sorted((chunked / "parts").glob("*/manifest.json"))
    ]
    assert [(m.first_page, m.end_page, m.page_count) for m in parts] == [
        (0, 4, 12),
        (4, 8, 12),
        (8, 12, 12),
    ]


def test_bad_page_range_reports_error(doc_dir: Path):
    for pages in ("3-2", "0-9", "x"):
        r = run_worker(doc_dir, extra_args=["--pages", pages])
        assert (
            r.returncode == 1
            and json.loads(r.stdout.splitlines()[-1])["type"] == "error"
        )


def test_chunk_inside_the_bibliography_is_dropped(
    tmp_path: Path, sample_pdf_path: Path
):
    d = tmp_path / "refs"
    d.mkdir()
    (d / "source.pdf").write_bytes(sample_pdf_path.read_bytes())
    assert run_worker(d, extra_args=["--pages", "0-12"]).returncode == 0
    whole = [e for e in _merged_elements(d)]
    shutil.rmtree(d / "parts")
    for first in range(0, 12, 3):
        assert (
            run_worker(d, extra_args=["--pages", f"{first}-{first + 3}"]).returncode
            == 0
        )
    assert [e[3] for e in _merged_elements(d)] == [e[3] for e in whole]


def test_missing_source_reports_error(tmp_path: Path):
    r = run_worker(tmp_path)
    assert r.returncode == 1
    last = json.loads(r.stdout.splitlines()[-1])
    assert last["type"] == "error" and "source.pdf" in last["message"]


def test_sigterm_mid_run_leaves_no_manifest(doc_dir: Path):
    env = {**os.environ, "PYTHONPATH": str(REPO), "PDFAR_INGEST_STAGE_DELAY": "30"}
    p = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "backend.audioreader.ingest",
            "--document-dir",
            str(doc_dir),
            "--mode",
            "native",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=env,
    )
    assert p.stdout is not None
    first = json.loads(p.stdout.readline())  # worker is up and inside the delayed stage
    assert first["type"] == "progress"
    time.sleep(0.5)
    t0 = time.time()
    p.send_signal(signal.SIGTERM)
    p.wait(timeout=5)
    assert time.time() - t0 < 5
    assert p.returncode != 0
    assert not list(doc_dir.glob("parts/*/manifest.json"))


def test_sample_pdf_native(tmp_path: Path, sample_pdf_path: Path):
    d = tmp_path / "fx"
    d.mkdir()
    (d / "source.pdf").write_bytes(sample_pdf_path.read_bytes())
    r = run_worker(d)
    assert r.returncode == 0, r.stderr
    m = check_manifest(part_path(d))
    els = [e for p in m.pages for e in p.elements]
    assert m.page_count == 12 and len(els) > 30
    assert all(
        e.type.value == "table"
        or (e.words and len(e.words) == len(e.spoken_text.split()))
        for e in els
    )
    assert not any(e.spoken_text.strip() == "Harbor Handbook" for e in els)
    assert any(e.type.value == "header" for e in els)
    assert not any("Doe, J." in e.spoken_text for e in els)  # bibliography skipped


# --------------------------------------------------------------------------- coordinates / native units


def test_normalize_bbox_bounds_and_degenerate():
    assert pdf.normalize_bbox(0, 0, 100, 200, 200, 400) == [0.0, 0.0, 500.0, 500.0]
    b = pdf.normalize_bbox(-5, -5, 300, 500, 200, 400)  # outside the page is clamped
    assert b == [0.0, 0.0, 1000.0, 1000.0]
    z = pdf.normalize_bbox(10, 10, 10, 10, 100, 100)
    assert z[0] < z[2] and z[1] < z[3]
    edge = pdf.normalize_bbox(100, 100, 100, 100, 100, 100)
    assert 0 <= edge[0] < edge[2] <= 1000 and 0 <= edge[1] < edge[3] <= 1000


def test_word_split_on_nbsp(tmp_path: Path):
    toks = pdf._split_word("a\u00a0bcd", 0, 10)
    assert [t for t, _, _ in toks] == ["a", "bcd"] and toks[0][2] <= toks[1][1]


def test_anchor_words_in_range(doc_dir: Path):
    doc = pdf.open_pdf(doc_dir / "source.pdf")
    a = pdf.extract_anchors(doc)
    for p in a["pages"]:
        assert p["words"]
        for w in p["words"]:
            x0, y0, x1, y1 = w["bbox"]
            assert 0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000
            assert {"block", "line", "word", "text"} <= w.keys()


def test_rasterize_names(doc_dir: Path):
    doc = pdf.open_pdf(doc_dir / "source.pdf")
    paths = pdf.rasterize(doc, doc_dir / "pages", dpi=30)
    assert [p.name for p in paths] == ["001.png", "002.png", "003.png", "004.png"]


# --------------------------------------------------------------------------- alignment


def W(text, x0, y0, x1, y1, block=0, line=0, word=0):
    return {
        "text": text,
        "bbox": [x0, y0, x1, y1],
        "block": block,
        "line": line,
        "word": word,
    }


NATIVE_WORDS = [
    W("Hello", 10, 10, 60, 30, word=0),
    W("brave", 70, 10, 120, 30, word=1),
    W("world", 130, 10, 180, 30, word=2),
]


def test_align_clean_uses_native_words():
    ws, spoken, bb = align.align_text_block(
        "Hello brave world", [0, 0, 200, 50], NATIVE_WORDS, set()
    )
    assert spoken == "Hello brave world" and len(ws) == 3 and bb == [10, 10, 180, 30]


def test_align_minor_ocr_difference_still_accepted():
    ws, spoken, _ = align.align_text_block(
        "**Hello** brave world", [0, 0, 200, 50], NATIVE_WORDS, set()
    )
    assert len(ws) == 3 and spoken == "Hello brave world"


def test_align_mismatch_falls_back_to_ocr_text():
    ws, spoken, bb = align.align_text_block(
        "Totally different sentence here now", [0, 0, 200, 50], NATIVE_WORDS, set()
    )
    assert (
        ws == []
        and spoken == "Totally different sentence here now"
        and bb == [0, 0, 200, 50]
    )


def test_align_no_text_layer():
    ws, spoken, _ = align.align_text_block(
        "Scanned words only", [0, 0, 200, 50], [], set()
    )
    assert ws == [] and spoken == "Scanned words only"


def test_align_inline_math_drops_words():
    ws, spoken, _ = align.align_text_block(
        "Hello $x^2$ world", [0, 0, 200, 50], NATIVE_WORDS, set()
    )
    assert ws == [] and "$x^2$" in spoken


def test_align_words_claimed_once():
    used: set[int] = set()
    a, _, _ = align.align_text_block(
        "Hello brave world", [0, 0, 200, 50], NATIVE_WORDS, used
    )
    b, spoken, _ = align.align_text_block(
        "Hello brave world", [0, 0, 200, 50], NATIVE_WORDS, used
    )
    assert len(a) == 3 and b == [] and spoken == "Hello brave world"


def test_align_page_types_and_dropped_figures():
    blocks = [
        {"type": "header", "bbox": [0, 0, 200, 50], "text": "# Hello brave world"},
        {"type": "figure", "bbox": [0, 60, 200, 100], "text": ""},
        {
            "type": "table",
            "bbox": [0, 110, 200, 150],
            "text": "<table><tr><td>a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>",
        },
        {"type": "formula", "bbox": [0, 160, 200, 200], "text": "$$E = mc^2$$"},
    ]
    d = align.align_page(blocks, NATIVE_WORDS)
    assert [x["type"] for x in d] == ["header", "table", "formula"]
    assert (
        len(d[0]["words"]) == 3
        and d[1]["spoken_text"] == "a, b. c, d"
        and d[1]["words"] == []
    )
    assert d[2]["latex"] == "E = mc^2"


def test_assemble_drops_empty_and_enforces_word_rule():
    drafts = [
        [
            {
                "type": "text",
                "bbox": [1, 1, 5, 5],
                "text": "  ",
                "spoken_text": "  ",
                "words": [],
            },
            {
                "type": "text",
                "bbox": [1, 1, 5, 5],
                "text": "a b",
                "spoken_text": "a b",
                "words": [{"text": "a", "bbox": [1, 1, 2, 2]}],
            },
        ]
    ]
    m = finalize.assemble_manifest("d", "t", [(100, 100)], drafts)
    els = m.pages[0].elements
    assert len(els) == 1 and els[0].id == "p0001_e001" and els[0].words == []


# --------------------------------------------------------------------------- OCR parsing

SAMPLE_OCR = (
    "<|ref|>title<|/ref|><|det|>[[100, 50, 500, 90]]<|/det|>\n# Intro\n\n"
    "<|ref|>text<|/ref|><|det|>[[100, 400, 900, 500]]<|/det|>\nSecond block\n\n"
    "<|ref|>text<|/ref|><|det|>[[100, 100, 900, 300]]<|/det|>\nFirst body\n\n"
    "<|ref|>image<|/ref|><|det|>[[0, 600, 999, 999]]<|/det|>\n\n"
    "<|ref|>page_number<|/ref|><|det|>[[480, 980, 520, 999]]<|/det|>\n3\n"
    "<|ref|>equation<|/ref|><|det|>[[100, 310, 900, 390]]<|/det|>\n\\[ x^2 \\]\n"
)


def test_parse_grounding():
    blocks = ocr.parse_grounding(SAMPLE_OCR)
    assert [b["type"] for b in blocks] == [
        "header",
        "text",
        "formula",
        "text",
        "figure",
    ]
    assert blocks[0]["text"] == "Intro"
    assert (
        blocks[1]["text"] == "First body"
    )  # reading order via XY cut, not emission order
    for b in blocks:
        x0, y0, x1, y1 = b["bbox"]
        assert 0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000
    assert all(b["text"] != "3" for b in blocks)  # page number dropped


def test_ocr_to_manifest_pipeline(tmp_path: Path):
    words = [
        W("Intro", 100, 50, 200, 90),
        W("First", 100, 100, 200, 140, block=1, word=0),
        W("body", 210, 100, 300, 140, block=1, word=1),
    ]
    drafts = [align.align_page(ocr.parse_grounding(SAMPLE_OCR), words)]
    stats = formulas.apply_formulas(drafts, None)
    m = finalize.assemble_manifest("d", "t", [(600, 800)], drafts)
    finalize.check_invariants(m)
    els = m.pages[0].elements
    assert [e.type.value for e in els] == ["header", "text", "formula", "text"]
    assert els[2].spoken_text == "x squared" and els[2].words == [] and stats.total == 1


# --------------------------------------------------------------------------- formulas


@pytest.mark.parametrize(
    ("latex", "spoken"),
    [
        ("x^2", "x squared"),
        ("a^3 + b^3", "a cubed plus b cubed"),
        (r"\frac{a}{b}", "a over b"),
        (r"\alpha + \beta = \gamma", "alpha plus beta equals gamma"),
        (r"x_{i}^{n}", "x sub i to the power n"),
        (r"\sqrt{x+1}", "square root of x plus 1"),
        (r"E = mc^2", "E equals mc squared"),
        (r"\sum_{i=1}^{n} x_i", "the sum of sub i equals 1 to the power n x sub i"),
        (r"a \leq b", "a is less than or equal to b"),
        (
            r"$$\int_0^\infty e^{-x} dx$$",
            "the integral of sub 0 to the power infinity e to the power minus x dx",
        ),
        (r"\pi r^2", "pi r squared"),
    ],
)
def test_rule_based_speaker(latex, spoken):
    assert formulas.speak_latex(latex) == spoken


def test_rule_based_never_leaves_backslash_or_empty():
    out = formulas.speak_latex(r"\foo{\bar} \mathbf{v} \cdot \vec{w}")
    assert out and "\\" not in out


def test_azure_config_from_env_and_no_key_leak():
    assert formulas.azure_config_from_env({}) is None
    assert (
        formulas.azure_config_from_env(
            {"AZURE_OPENAI_ENDPOINT": "https://x", "AZURE_OPENAI_API_KEY": "k"}
        )
        is None
    )
    cfg = formulas.azure_config_from_env(
        {
            "AZURE_OPENAI_ENDPOINT": "https://x",
            "AZURE_OPENAI_API_KEY": "SECRET",
            "AZURE_OPENAI_DEPLOYMENT": "gpt",
        }
    )
    assert cfg and cfg.api_version == formulas.DEFAULT_API_VERSION
    assert "SECRET" not in repr(cfg) and "SECRET" not in str(cfg)


class FakeSpeaker:
    def __init__(self):
        self.calls: list[str] = []

    async def speak(self, latex: str) -> str:
        self.calls.append(latex)
        if "boom" in latex:
            raise RuntimeError("api down")
        if "bad" in latex:
            return "has \\latex left"
        return f"spoken<{latex}>"


async def test_translate_partial_failure_falls_back():
    sp = FakeSpeaker()
    out, stats = await formulas.translate_formulas(
        ["x", "boom^2", "bad", "y"], sp, concurrency=2
    )
    assert out == ["spoken<x>", "boom squared", "bad", "spoken<y>"]
    assert (stats.total, stats.azure, stats.rule_based, stats.failures) == (4, 2, 2, 1)
    assert stats.as_meta()["source"] == "mixed"


async def test_translate_without_speaker_marks_stub():
    out, stats = await formulas.translate_formulas(["x^2"], None)
    assert out == ["x squared"] and stats.as_meta()["source"] == "rule_based_stub"


async def test_azure_speaker_uses_client_with_deployment():
    seen = {}

    class Msg:
        content = " one over x "

    class Resp:
        choices = (type("C", (), {"message": Msg()})(),)

    class Completions:
        async def create(self, **kw):
            seen.update(kw)
            return Resp()

    client = type(
        "Cl", (), {"chat": type("Ch", (), {"completions": Completions()})()}
    )()
    cfg = formulas.AzureConfig("https://x", "k", "dep")
    assert (
        await formulas.AzureFormulaSpeaker(cfg, client=client).speak("1/x")
        == "one over x"
    )
    assert seen["model"] == "dep" and seen["messages"][1]["content"] == "1/x"


def test_apply_formulas_inline_math_and_formula_blocks():
    drafts = [
        [
            {
                "type": "text",
                "bbox": [0, 0, 1, 1],
                "text": "Let $x^2$ be",
                "spoken_text": "Let $x^2$ be",
                "words": [{"text": "w", "bbox": [0, 0, 1, 1]}],
            },
            {
                "type": "formula",
                "bbox": [0, 0, 1, 1],
                "text": "a^3",
                "spoken_text": "a^3",
                "words": [],
                "latex": "a^3",
            },
        ]
    ]
    sp = FakeSpeaker()
    stats = formulas.apply_formulas(drafts, sp)
    assert (
        drafts[0][0]["spoken_text"] == "Let spoken<x^2> be"
        and drafts[0][0]["words"] == []
    )
    assert drafts[0][1]["spoken_text"] == "spoken<a^3>" and stats.azure == 2


# --------------------------------------------------------------------------- misc


def test_reporter_monotonic(capsys):
    import io

    buf = io.StringIO()
    r = Reporter(buf)
    r.progress("ocr", 0.5)
    r.progress("rasterize", 1.0)  # would go backwards; clamped
    vals = [json.loads(x)["progress"] for x in buf.getvalue().splitlines()]
    assert vals == sorted(vals)


def test_native_header_footer_needs_repeat():
    # a single page with a numeric margin line drops the page number but keeps real text
    page = {
        "width_pt": 600,
        "height_pt": 800,
        "words": [
            W("Body", 100, 400, 200, 420, 0, 0, 0),
            W("12", 480, 960, 520, 980, 1, 0, 0),
        ],
    }
    d = native.build_drafts({"pages": [page]})
    assert [x["spoken_text"] for x in d[0]] == ["Body"]


# -- finalize invariants / native edge cases (coverage additions) ----------------


def _manifest(elements: list[dict], page_count: int = 1) -> Manifest:
    return Manifest.model_validate(
        {
            "document_id": "doc_000000000000",
            "title": "t",
            "page_count": page_count,
            "first_page": 0,
            "end_page": page_count,
            "page_sizes": [[600, 800]] * page_count,
            "pages": [
                {"index": 0, "width_pt": 600, "height_pt": 800, "elements": elements}
            ],
        }
    )


def _el(id="p0001_e001", type="text", bbox=(0, 0, 10, 10), spoken="a b", words=None):
    return {
        "id": id,
        "type": type,
        "bbox": list(bbox),
        "text": spoken,
        "spoken_text": spoken,
        "words": words or [],
    }


def _w(text, bbox=(0, 0, 5, 5)):
    return {"text": text, "bbox": list(bbox)}


@pytest.mark.parametrize(
    ("elements", "page_count", "message"),
    [
        ([_el(), _el()], 1, "duplicate id"),
        ([_el(bbox=(5, 5, 5, 9))], 1, "bad bbox"),
        ([_el(bbox=(0, 0, 10, 1001))], 1, "bad bbox"),
        ([_el(spoken=" ")], 1, "empty spoken_text"),
        ([_el(type="formula", words=[_w("a"), _w("b")])], 1, "empty words"),
        ([_el(words=[_w("a")])], 1, "word count mismatch"),
        ([_el(words=[_w("a"), _w("b", (9, 9, 5, 5))])], 1, "bad bbox"),
        ([_el()], 2, "page range does not match"),
    ],
)
def test_check_invariants_rejects(elements, page_count, message):
    with pytest.raises(ValueError, match=message):
        finalize.check_invariants(_manifest(elements, page_count))


def test_check_invariants_accepts_valid():
    finalize.check_invariants(
        _manifest([_el(words=[_w("a"), _w("b", (5, 5, 9, 9))]), _el("p0001_e002")])
    )


def test_write_manifest_is_atomic_and_refuses_invalid(tmp_path: Path):
    with pytest.raises(ValueError):
        finalize.write_manifest(tmp_path, _manifest([_el(), _el()]))
    assert not list(tmp_path.rglob("manifest.json*"))
    path = finalize.write_manifest(tmp_path, _manifest([_el()]))
    assert Manifest.model_validate_json(path.read_text()).page_count == 1
    assert not list(tmp_path.rglob("*.tmp"))


def test_assemble_mismatched_page_arrays_raise():
    with pytest.raises(ValueError):
        finalize.assemble_manifest("doc_000000000000", "t", [(1.0, 1.0)], [])


def test_native_empty_document_and_repeated_running_header_removed():
    assert native.build_drafts({"pages": []}) == []
    pages = [
        {
            "width_pt": 600,
            "height_pt": 800,
            "words": [
                W("Running", 100, 10, 200, 30, 0, 0, 0),
                W("Title", 210, 10, 300, 30, 0, 0, 1),
                W(f"Body{n}", 100, 400, 200, 420, 1, 0, 0),
            ],
        }
        for n in range(4)
    ]
    drafts = native.build_drafts({"pages": pages})
    assert [[d["spoken_text"] for d in p] for p in drafts] == [
        [f"Body{n}"] for n in range(4)
    ]


@pytest.mark.parametrize(
    ("latex", "spoken"),
    [
        (r"\binom{n}{k}", "n choose k"),
        (r"a \pmod{n}", "a mod n"),
        (r"\hat{x} + \vec{v}", "x hat plus v vector"),
        (r"\arcsin x", "arc sine x"),
        (r"\overset{def}{=} y", "equals y"),
    ],
)
def test_latex_tables_cover_extra_commands(latex: str, spoken: str) -> None:
    assert formulas.speak_latex(latex) == spoken


def test_encrypted_source_is_read_with_the_password_from_stdin(tmp_path: Path) -> None:
    doc_dir = tmp_path / "doc-enc"
    doc_dir.mkdir()
    plain = make_pdf(tmp_path / "plain.pdf")
    with pymupdf.open(plain) as document:
        document.save(
            doc_dir / "source.pdf",
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw="pw",
            owner_pw="owner",
        )
    wrong = run_worker(doc_dir, extra_args=["--password-stdin"], input="nope\n")
    assert wrong.returncode == 1 and "Invalid encrypted PDF password" in wrong.stdout
    right = run_worker(doc_dir, extra_args=["--password-stdin"], input="pw\n")
    assert right.returncode == 0, right.stderr
    assert check_manifest(part_path(doc_dir)).page_count == 4
    with pymupdf.open(doc_dir / "source.pdf") as stored:
        assert stored.needs_pass


def test_formula_llm_falls_back_to_the_project_wide_ai_api_settings():
    env = {"AI_API_URL": "https://proxy", "AI_API_KEY": "SECRET", "AI_MODEL_NAME": "m1"}
    cfg = formulas.azure_config_from_env(env)
    assert (cfg.endpoint, cfg.deployment) == ("https://proxy", "m1")
    assert "SECRET" not in repr(cfg)
    default_model = formulas.azure_config_from_env(
        {k: v for k, v in env.items() if k != "AI_MODEL_NAME"}
    )
    assert default_model.deployment == formulas.DEFAULT_AI_MODEL
    # the Azure variables win when both are set
    both = formulas.azure_config_from_env(
        {
            **env,
            "AZURE_OPENAI_ENDPOINT": "https://az",
            "AZURE_OPENAI_API_KEY": "k",
            "AZURE_OPENAI_DEPLOYMENT": "d",
        }
    )
    assert (both.endpoint, both.deployment) == ("https://az", "d")
    assert formulas.azure_config_from_env({"AI_API_URL": "https://proxy"}) is None


def test_ocr_reuses_pages_it_already_recognised(tmp_path: Path):
    class Engine:
        calls = 0
        model_id = "m"
        page_seconds: list = []
        peak_gb = 0

        def page_to_raw(self, png):
            Engine.calls += 1
            return "<|ref|>text<|/ref|><|det|>[[0, 0, 900, 100]]<|/det|>\nhello world"

        def close(self):
            pass

    pngs = [tmp_path / "001.png", tmp_path / "002.png"]
    ocr.run_ocr(pngs, tmp_path / "ocr", engine=Engine())
    ocr.run_ocr(pngs, tmp_path / "ocr", engine=Engine())
    assert Engine.calls == 2  # the second run read the files of the first
    assert not list((tmp_path / "ocr").glob("*.tmp"))


class _CountingSpeaker:
    def __init__(self, fail: set[str] = frozenset()):
        self.calls: list[str] = []
        self.fail = fail

    async def speak(self, latex: str) -> str:
        self.calls.append(latex)
        if latex in self.fail:
            raise RuntimeError("boom")
        return f"spoken {latex}"


def _translate(latexes, speaker, cache):
    import asyncio

    return asyncio.run(formulas.translate_formulas(latexes, speaker, cache=cache))


def test_formula_cache_asks_the_llm_once_per_formula_across_runs(tmp_path: Path):
    path = tmp_path / "cache.jsonl"
    first = _CountingSpeaker()
    out, stats = _translate(["a", "b", "a"], first, formulas.FormulaCache(path, "m"))
    assert out == ["spoken a", "spoken b", "spoken a"]
    assert sorted(first.calls) == ["a", "b"]  # a repeated formula is asked once
    assert (stats.total, stats.azure, stats.cached) == (3, 3, 0)

    again = _CountingSpeaker()
    out, stats = _translate(["b", "c", "a"], again, formulas.FormulaCache(path, "m"))
    assert out == ["spoken b", "spoken c", "spoken a"]
    assert again.calls == ["c"]  # a new process reads the file the first one wrote
    assert (stats.azure, stats.cached, stats.rule_based) == (3, 2, 0)
    assert stats.as_meta()["cached"] == 2


def test_formula_cache_is_per_model_and_skips_failures(tmp_path: Path):
    path = tmp_path / "cache.jsonl"
    _translate(["a"], _CountingSpeaker(), formulas.FormulaCache(path, "m1"))
    other = _CountingSpeaker(fail={"b"})
    out, stats = _translate(["a", "b"], other, formulas.FormulaCache(path, "m2"))
    assert sorted(other.calls) == [
        "a",
        "b",
    ]  # another model does not reuse m1's answers
    assert (
        out[1] == formulas.speak_latex("b")
        and stats.failures == 1
        and stats.rule_based == 1
    )
    assert (
        formulas.FormulaCache(path, "m2").get("b") is None
    )  # a failure is retried next time


def test_formula_cache_survives_a_truncated_last_line(tmp_path: Path):
    path = tmp_path / "cache.jsonl"
    cache = formulas.FormulaCache(path, "m")
    cache.put("a", "spoken a")
    with path.open("a") as handle:
        handle.write('{"k": "cut')
    again = formulas.FormulaCache(path, "m")
    assert again.get("a") == "spoken a" and len(again) == 1


def test_no_cache_without_a_speaker(tmp_path: Path):
    out, stats = _translate(
        ["x^2"], None, formulas.FormulaCache(tmp_path / "c.jsonl", "m")
    )
    assert (
        out == ["x squared"]
        and stats.cached == 0
        and not (tmp_path / "c.jsonl").exists()
    )
