import shutil
from pathlib import Path
from zipfile import ZipFile

import pymupdf
from PIL import Image

from backend.files.encrypted_pdf import decrypt_pdf_file


def _safe_extract_images(archive: Path, target: Path) -> list[Path]:
    """Extract supported archive members while preventing path traversal."""
    extensions = {".png", ".jpg", ".jpeg", ".webp"}
    paths: list[Path] = []
    target_root = target.resolve()
    with ZipFile(archive) as source:
        for member in source.infolist():
            destination = (target / member.filename).resolve()
            if target_root not in destination.parents:
                continue
            if Path(member.filename).suffix.lower() not in extensions:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open(member) as input_file, destination.open("wb") as output:
                shutil.copyfileobj(input_file, output)
            paths.append(destination)
    return sorted(paths)


def render_pdf(file_path: Path, target: Path) -> list[Path]:
    """Render a PDF into PNG files in the runtime target directory."""
    with pymupdf.open(file_path) as document:
        paths = []
        for page_number, page in enumerate(document, start=1):
            image_path = target / f"page_{page_number}.png"
            page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False).save(image_path)
            paths.append(image_path)
    return paths


def prepare_images(
    file_path: Path, target: Path, password: str | None = None
) -> list[Path]:
    """Prepare any supported input file as runtime image paths."""
    if file_path.name.lower().endswith(".pdf.enc"):
        if not password:
            raise ValueError("A password is required for encrypted PDFs")
        decrypted_pdf = target / "source.pdf"
        decrypted_pdf.write_bytes(decrypt_pdf_file(file_path, password))
        return render_pdf(decrypted_pdf, target)
    if file_path.suffix.lower() == ".pdf":
        return render_pdf(file_path, target)
    if file_path.suffix.lower() == ".zip":
        return _safe_extract_images(file_path, target)
    with Image.open(file_path) as image:
        image.verify()
    return [file_path]
