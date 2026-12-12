import gc
import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.audioreader.contracts import COORD_MAX
from backend.audioreader.ingest.pdf import write_json

_LOG = logging.getLogger("pdfar.ingest.ocr")
_DEFAULT_MODEL = "mlx-community/DeepSeek-OCR-2-bf16"
_PROMPT = "<|grounding|>Convert the document to markdown."
_MAX_TOKENS = 4096

_BLOCK_RE = re.compile(
    r"<\|ref\|>(.*?)<\|/ref\|>\s*"
    r"<\|det\|>\[\[(\d+),\s*(\d+),\s*(\d+),\s*(\d+)\]\]"
    r"<\|/det\|>(.*?)(?=<\|ref\|>|\Z)",
    re.DOTALL,
)
_TYPE_MAP = {
    "title": "header", "sub_title": "header", "section_header": "header", "header": "header",
    "table": "table",
    "equation": "formula", "formula": "formula", "interline_equation": "formula",
    "image": "figure", "figure": "figure", "chart": "figure", "image_caption_skip": "figure",
}  # fmt: skip
# Page furniture that must not be read aloud.
_FURNITURE = {"page_header", "page_footer", "page_number", "footer", "running_header"}


@dataclass
class _RawBlock:
    type: str
    bbox: list[float]
    text: str


def _norm_bbox(x0: int, y0: int, x1: int, y1: int) -> list[float] | None:
    """DeepSeek grounding is 0-999; widen to the [0,1000] manifest space and clamp."""
    s = COORD_MAX / 999.0
    b = [min(max(v * s, 0.0), COORD_MAX) for v in (x0, y0, x1, y1)]
    if b[2] <= b[0] or b[3] <= b[1]:
        return None
    return [round(v, 3) for v in b]


def parse_grounding(raw: str) -> list[dict[str, Any]]:
    """Parse ``<|ref|>type<|/ref|><|det|>[[x0,y0,x1,y1]]<|/det|>content`` into blocks."""
    blocks: list[dict[str, Any]] = []
    for m in _BLOCK_RE.finditer(raw):
        label = m.group(1).strip().lower()
        if label in _FURNITURE:
            continue
        bbox = _norm_bbox(*(int(g) for g in m.groups()[1:5]))
        if bbox is None:
            continue
        btype = _TYPE_MAP.get(label, "text")
        text = m.group(6).strip()
        if btype == "header":
            text = re.sub(r"^#+\s*", "", text)
        blocks.append({"type": btype, "bbox": bbox, "text": text})
    return _xy_cut_sort(blocks)


def _xy_cut_sort(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Approximate reading order (recursive XY cut, as in daily-utils)."""
    if len(blocks) <= 1:
        return blocks
    bx = sorted(blocks, key=lambda b: b["bbox"][0])
    reach = bx[0]["bbox"][2]
    for i in range(1, len(bx)):
        if bx[i]["bbox"][0] >= reach:
            return _xy_cut_sort(bx[:i]) + _xy_cut_sort(bx[i:])
        reach = max(reach, bx[i]["bbox"][2])
    by = sorted(blocks, key=lambda b: b["bbox"][1])
    reach = by[0]["bbox"][3]
    for i in range(1, len(by)):
        if by[i]["bbox"][1] >= reach:
            return _xy_cut_sort(by[:i]) + _xy_cut_sort(by[i:])
        reach = max(reach, by[i]["bbox"][3])
    return sorted(by, key=lambda b: (b["bbox"][1], b["bbox"][0]))


def prepare_model_dir(model_id: str) -> str:
    """Return a local directory mlx-vlm can load without ``trust_remote_code``.

    The mlx-community checkpoint ships ``auto_map`` entries pointing at its remote
    ``modeling_*.py`` (which imports torchvision/matplotlib just to be inspected) and a
    ``processor_class`` name mlx-vlm does not provide. We keep the weights in the HF cache
    and build a thin directory of symlinks with those two entries patched.
    A local directory path is used as is when it already looks usable.
    """
    # lazy: optional uv group
    from huggingface_hub import snapshot_download

    src = Path(model_id)
    if not src.is_dir():
        try:
            src = Path(snapshot_download(model_id, local_files_only=True))
        except Exception:  # noqa: BLE001 - not cached yet: download (resumable)
            src = Path(snapshot_download(model_id))
    cache = Path(
        os.environ.get("PDFAR_MODEL_CACHE", Path.home() / ".cache" / "pdfar" / "models")
    )
    dst = cache / re.sub(r"[^A-Za-z0-9_.-]+", "--", model_id.strip("/"))
    dst.mkdir(parents=True, exist_ok=True)
    patched = ("config.json", "processor_config.json")
    for f in src.iterdir():
        # remote-code .py files are deliberately not linked: nothing may be executed from the repo
        if f.name in patched or f.suffix == ".py":
            continue
        target = dst / f.name
        if target.is_symlink() and target.resolve() != f.resolve():
            target.unlink()
        if not target.exists() and not target.is_symlink():
            target.symlink_to(f.resolve())
    cfg = json.loads((src / "config.json").read_text(encoding="utf-8"))
    cfg.pop("auto_map", None)
    for sub in ("language_config",):
        if isinstance(cfg.get(sub), dict):
            cfg[sub].pop("auto_map", None)
    (dst / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    pcfg_path = src / "processor_config.json"
    if pcfg_path.exists():
        pcfg = json.loads(pcfg_path.read_text(encoding="utf-8"))
        pcfg["processor_class"] = "DeepseekOCR2Processor"
        (dst / "processor_config.json").write_text(
            json.dumps(pcfg, indent=2), encoding="utf-8"
        )
    return str(dst)


class _OcrEngine:
    def __init__(self, model_id: str | None = None) -> None:
        self.model_id = model_id or os.environ.get("MLX_OCR_MODEL") or _DEFAULT_MODEL
        self._model: Any = None
        self._processor: Any = None
        self._config: Any = None
        self.page_seconds: list[float] = []
        self.peak_gb: float = 0.0

    def _load(self) -> None:
        if self._model is not None:
            return
        # lazy: optional uv group
        from mlx_vlm import load
        from mlx_vlm.utils import load_config

        path = prepare_model_dir(self.model_id)
        self._model, self._processor = load(path)
        self._config = load_config(path)

    def page_to_raw(self, image_path: Path) -> str:
        self._load()
        # lazy: optional uv group
        from mlx_vlm import generate
        from mlx_vlm.prompt_utils import apply_chat_template

        prompt = apply_chat_template(
            self._processor, self._config, _PROMPT, num_images=1
        )
        started = time.perf_counter()
        out = generate(
            self._model,
            self._processor,
            prompt,
            image=[str(image_path)],
            max_tokens=_MAX_TOKENS,
            temperature=0.0,
            verbose=False,
        )
        self.page_seconds.append(round(time.perf_counter() - started, 2))
        self._note_peak()
        return getattr(out, "text", out) if not isinstance(out, str) else out

    def _note_peak(self) -> None:
        try:
            # lazy: optional uv group
            import mlx.core as mx

            peak = getattr(mx, "get_peak_memory", None) or mx.metal.get_peak_memory
            self.peak_gb = round(peak() / 1e9, 2)
        except Exception as exc:  # noqa: BLE001 - stats only
            _LOG.debug("mlx peak memory unavailable: %s", type(exc).__name__)

    def close(self) -> None:
        self._model = self._processor = self._config = None
        gc.collect()
        try:
            # lazy: optional uv group
            import mlx.core as mx

            clear = getattr(mx, "clear_cache", None) or mx.metal.clear_cache
            clear()
        except Exception as exc:  # noqa: BLE001 - best effort; exit frees memory anyway
            _LOG.debug("mlx cache clear failed: %s", type(exc).__name__)


def run_ocr(
    page_pngs: list[Path],
    out_dir: Path,
    engine: _OcrEngine | None = None,
    on_page: Callable[[int, int], None] | None = None,
    check_cancel: Callable[[], None] | None = None,
    first_page: int = 0,
) -> list[list[dict[str, Any]] | None]:
    """OCR every page; write ``NNN.raw.txt`` (model output) and ``NNN.json`` ({blocks:[...]}).

    Returns blocks per page, or ``None`` for a page whose OCR failed (the worker then falls
    back to native extraction for that page). Raw files of pages that were already recognised are
    reused (a retried or overlapping range does not repeat OCR; ``PDFAR_OCR_REUSE=0`` turns this off);
    the model is not even loaded if every page is cached.
    """
    reuse = os.environ.get("PDFAR_OCR_REUSE") != "0"
    engine = engine or _OcrEngine()
    result: list[list[dict[str, Any]] | None] = []
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        for i, png in enumerate(page_pngs):
            if check_cancel:
                check_cancel()
            number = (
                first_page + i + 1
            )  # file names carry the page number in the document
            raw_path = out_dir / f"{number:03d}.raw.txt"
            blocks: list[dict[str, Any]] | None
            try:
                if reuse and raw_path.is_file():
                    raw = raw_path.read_text(encoding="utf-8")
                else:
                    raw = engine.page_to_raw(png)
                    partial = raw_path.with_name(raw_path.name + ".tmp")
                    partial.write_text(raw, encoding="utf-8")
                    partial.replace(
                        raw_path
                    )  # a killed worker never leaves a truncated file
                blocks = parse_grounding(raw)
                if not blocks and raw.strip():
                    # model answered without grounding tags: treat the whole answer as text
                    blocks = [
                        {
                            "type": "text",
                            "bbox": [0.0, 0.0, COORD_MAX, COORD_MAX],
                            "text": raw.strip(),
                        }
                    ]
                    _LOG.warning("page %d: no grounding tags in OCR output", number)
            except Exception as exc:  # noqa: BLE001 - one bad page must not sink the document
                _LOG.warning(
                    "page %d: OCR failed (%s); native fallback",
                    number,
                    type(exc).__name__,
                )
                blocks = None
            write_json(out_dir / f"{number:03d}.json", {"blocks": blocks or []})
            result.append(blocks)
            if on_page:
                on_page(i + 1, len(page_pngs))
    finally:
        engine.close()
    return result
