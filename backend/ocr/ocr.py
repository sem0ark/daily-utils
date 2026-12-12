import importlib
import json
import logging
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from backend.config import OUTPUT_DIR
from backend.files.inputs import prepare_images
from backend.jobs import Job, JobRejected
from backend.processor_base import BaseProcessor

logger = logging.getLogger(__name__)
PROCESSOR_NAME = "ocr"


def _markdown_path(job: Job, image_number: int) -> Path:
    """Return the durable markdown path for one processed image."""
    file_stem = Path(job.file_name).stem or "upload"
    return OUTPUT_DIR / f"{file_stem}-{image_number:04}.md"


def _checkpoint_path(job: Job) -> Path:
    return OUTPUT_DIR / f".ocr-{job.job_id}.json"


def _source_cache_path(job: Job, file_path: Path) -> Path:
    source_directory = OUTPUT_DIR / ".ocr-sources"
    return source_directory / f"{job.job_id}{file_path.suffix}"


def _write_checkpoint(
    job: Job,
    source_path: Path,
    total_pages: int,
    completed_pages: int,
) -> None:
    checkpoint = _checkpoint_path(job)
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text(
        json.dumps(
            {
                "source_path": str(source_path),
                "total_pages": total_pages,
                "completed_pages": completed_pages,
            }
        ),
        encoding="utf-8",
    )


async def process_ocr(
    job: Job,
    file_path: Path,
    ocr: Callable[[Path], Awaitable[str]],
) -> None:
    """Render an upload, process each page, and publish progress on the job."""
    logger.info(f"[OCR] Starting OCR processing for job {job.job_id}")
    temporary = Path(tempfile.mkdtemp(prefix=f"daily-utils-{job.job_id}-"))
    checkpoint = _checkpoint_path(job)
    source_cache = _source_cache_path(job, file_path)
    source_cache.parent.mkdir(parents=True, exist_ok=True)
    source_path = file_path
    try:
        if file_path.name.lower().endswith(".pdf.enc"):
            if not job.private("password"):
                raise ValueError("A password is required for encrypted PDFs")
            source_path = file_path
        else:
            if not source_cache.exists():
                shutil.copyfile(file_path, source_cache)
            source_path = source_cache
        rendered_paths = prepare_images(source_path, temporary, job.private("password"))
        if not rendered_paths:
            raise ValueError("No supported images found in the uploaded archive")
        logger.info(f"[OCR] Job {job.job_id}: extracted {len(rendered_paths)} images")
        with job.lock:
            job.total_pages = len(rendered_paths)
            job.pages = []
            job.pages_completed = 0
            job.status = "processing"
            job.message = f"Processing {len(rendered_paths)} page(s)"
        for page_number, image_path in enumerate(rendered_paths, start=1):
            with job.lock:
                if job.cancelled:
                    logger.info(
                        f"[OCR] Job {job.job_id} was cancelled, returning early"
                    )
                    return
            output_path = _markdown_path(job, page_number)
            if output_path.is_file():
                # Preserve the existing page result cache and avoid paying for
                # OCR again when a previous attempt stopped part-way through.
                markdown = output_path.read_text(encoding="utf-8")
            else:
                logger.debug(f"[OCR] Job {job.job_id}: processing page {page_number}")
                markdown = await ocr(image_path)
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(markdown, encoding="utf-8")
            with job.lock:
                job.pages.append(markdown)
                job.pages_completed = page_number
                job.progress = int(job.pages_completed / job.total_pages * 100)
                job.message = (
                    f"Processed page {job.pages_completed} of {job.total_pages}"
                )
            _write_checkpoint(job, source_path, len(rendered_paths), page_number)
        logger.info(f"[OCR] Job {job.job_id}: OCR processing completed successfully")
        with job.lock:
            job.status = "completed"
            job.progress = 100
            job.message = "Processing complete"
        checkpoint.unlink(missing_ok=True)
        if source_path == source_cache:
            source_cache.unlink(missing_ok=True)
    except Exception as exception:
        logger.exception(f"[OCR] Job {job.job_id}: OCR processing failed")
        with job.lock:
            if not job.cancelled:
                job.status = "failed"
                job.message = "Processing failed"
                job.error = str(exception)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
        file_path.unlink(missing_ok=True)


class OCRProcessor(BaseProcessor):
    """Own the OCR processor's MLX dependency and lifecycle."""

    max_parallel_processes = 1

    def __init__(self) -> None:
        """Create the MLX engine only when OCR is selected by the server."""
        mlx_module = importlib.import_module("backend.ocr.mlx_engine")
        self.engine = mlx_module.MLXEngine()

    def validate_upload(self, job: Job, file_path: Path) -> None:
        if job.file_name.lower().endswith(".pdf.enc") and not job.private("password"):
            raise JobRejected(400, "A password is required for encrypted PDFs")

    async def process(self, job: Job, file_path: Path) -> None:
        """Run OCR using this processor's private engine."""
        await process_ocr(job, file_path, self.engine.ocr)

    async def stop(self) -> None:
        await self.engine.stop()


def create_processor() -> OCRProcessor:
    """Create OCR and its optional MLX dependencies together."""
    return OCRProcessor()
