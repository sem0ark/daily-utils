import os
from pathlib import Path
from typing import Any

from backend.audioreader.contracts import COORD_MAX, Manifest


def assemble_manifest(
    document_id: str,
    title: str,
    page_sizes: list[tuple[float, float]],
    drafts: list[list[dict[str, Any]]],
    first_page: int = 0,
    all_page_sizes: list[tuple[float, float]] | None = None,
) -> Manifest:
    """Assign ``p<page>_e<n>`` ids in reading order, dropping elements with empty speech.

    ``page_sizes`` and ``drafts`` cover only the converted pages, starting at ``first_page``;
    ``all_page_sizes`` covers the whole document (default: just the converted pages).
    """
    everything = all_page_sizes or page_sizes
    pages = []
    for index, ((w, h), page_drafts) in enumerate(
        zip(page_sizes, drafts, strict=True), start=first_page
    ):
        counter = 0
        elements = []
        for d in page_drafts:
            spoken = " ".join(d["spoken_text"].split())
            if not spoken:
                continue
            words = d.get("words") or []
            if words and len(words) != len(spoken.split()):
                words = []
            counter += 1
            elements.append(
                {
                    "id": f"p{index + 1:04d}_e{counter:03d}",
                    "type": d["type"],
                    "bbox": d["bbox"],
                    "text": d.get("text") or spoken,
                    "spoken_text": spoken,
                    "words": words,
                }
            )
        pages.append(
            {"index": index, "width_pt": w, "height_pt": h, "elements": elements}
        )
    return Manifest.model_validate(
        {
            "document_id": document_id,
            "title": title,
            "page_count": len(everything),
            "first_page": first_page,
            "end_page": first_page + len(pages),
            "page_sizes": [list(size) for size in everything],
            "pages": pages,
        }
    )


def _check_bbox(bbox: list[float], where: str) -> None:
    x0, y0, x1, y1 = bbox
    if not (0 <= x0 < x1 <= COORD_MAX and 0 <= y0 < y1 <= COORD_MAX):
        raise ValueError(f"bad bbox {bbox} at {where}")


def check_invariants(m: Manifest) -> None:
    """Contract section 1 invariants beyond what pydantic enforces."""
    seen: set[str] = set()
    for page in m.pages:
        for el in page.elements:
            where = f"page {page.index} {el.id}"
            if el.id in seen:
                raise ValueError(f"duplicate id {el.id}")
            seen.add(el.id)
            _check_bbox(el.bbox, where)
            if not el.spoken_text.strip():
                raise ValueError(f"empty spoken_text at {where}")
            if el.type in ("formula", "table") and el.words:
                raise ValueError(f"{el.type} must have empty words at {where}")
            if el.words and len(el.words) != len(el.spoken_text.split()):
                raise ValueError(f"word count mismatch at {where}")
            for w in el.words:
                _check_bbox(w.bbox, where)
    if len(m.page_sizes) != m.page_count:
        raise ValueError("page_sizes does not match page_count")
    if not 0 <= m.first_page <= m.end_page <= m.page_count:
        raise ValueError("page range outside the document")
    if m.end_page - m.first_page != len(m.pages):
        raise ValueError("page range does not match the pages")
    for offset, page in enumerate(m.pages):
        if page.index != m.first_page + offset:
            raise ValueError(f"page index {page.index} out of sequence")


def part_dir(document_dir: Path, first_page: int, end_page: int) -> Path:
    """Where the job for pages ``[first_page, end_page)`` keeps its output."""
    return document_dir / "parts" / f"{first_page:05d}-{end_page:05d}"


def write_manifest(document_dir: Path, manifest: Manifest) -> Path:
    check_invariants(manifest)
    directory = part_dir(document_dir, manifest.first_page, manifest.end_page)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / "manifest.json.tmp"
    final = directory / "manifest.json"
    tmp.write_text(manifest.model_dump_json(), encoding="utf-8")
    os.replace(tmp, final)
    return final
