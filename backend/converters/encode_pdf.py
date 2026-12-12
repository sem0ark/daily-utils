import asyncio
import tempfile
from pathlib import Path

from backend.files.encrypted_pdf import encrypt_pdf
from backend.jobs import Job, JobRejected
from backend.processor_base import BaseProcessor

PROCESSOR_NAME = "encode-pdf"


def process_encode_pdf(job: Job, file_path: Path, password: str) -> None:
    work_dir = Path(tempfile.mkdtemp(prefix=f"daily-utils-{job.job_id}-"))
    result = work_dir / f"{Path(job.file_name).stem or 'document'}.pdf.enc"
    try:
        pdf = file_path.read_bytes()
        with job.lock:
            job.status = "processing"
            job.progress = 25
            job.message = "Encrypting PDF"
        result.write_bytes(encrypt_pdf(pdf, password))
        with job.lock:
            job.result_path = result
            job.result_paths = [result]
            job.status = "completed"
            job.progress = 100
            job.message = "Encrypted PDF ready"
    except (OSError, ValueError) as exception:
        with job.lock:
            if not job.cancelled:
                job.status = "failed"
                job.message = "Encryption failed"
                job.error = str(exception)
        if job.status != "completed":
            import shutil

            shutil.rmtree(work_dir, ignore_errors=True)
    finally:
        file_path.unlink(missing_ok=True)


class EncodePDFProcessor(BaseProcessor):
    max_parallel_processes = 5

    def validate_upload(self, job: Job, file_path: Path) -> None:
        if not job.private("password"):
            raise JobRejected(400, "An encryption password is required")

    async def process(self, job: Job, file_path: Path) -> None:
        await asyncio.to_thread(
            process_encode_pdf, job, file_path, job.forget("password") or ""
        )

    async def stop(self) -> None:
        return


def create_processor() -> EncodePDFProcessor:
    return EncodePDFProcessor()
