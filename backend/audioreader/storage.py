import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from backend.audioreader.contracts import Manifest
from backend.jobs import Job

_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _atomic_write(file_path: Path, data: str) -> None:
    temporary_path = file_path.with_name(file_path.name + ".tmp")
    temporary_path.write_text(data)
    os.replace(temporary_path, file_path)


class Storage:
    """Per-document directories under ``<data>/documents/<document id>``.

    A document is created by its first ingest job and takes that job's id. Every later job
    converts another page range of the same ``source.pdf``::

        document.json          title, page count, encrypted flag
        source.pdf             as uploaded (still encrypted when it was)
        jobs/<job id>.json     one record per ingest job
        parts/<start>-<end>/   manifest.json of the pages that job converted
    """

    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "documents"
        self.root.mkdir(parents=True, exist_ok=True)

    def directory(self, document_id: str) -> Path:
        if not _ID_RE.match(document_id):
            raise KeyError(document_id)
        return self.root / document_id

    def source_path(self, document_id: str) -> Path:
        return self.directory(document_id) / "source.pdf"

    def part_manifest_path(self, document_id: str, first: int, end: int) -> Path:
        return (
            self.directory(document_id)
            / "parts"
            / f"{first:05d}-{end:05d}"
            / "manifest.json"
        )

    def _jobs_dir(self, document_id: str) -> Path:
        return self.directory(document_id) / "jobs"

    # -- document and job records -----------------------------------------

    def save_document(self, document_id: str, record: dict[str, Any]) -> None:
        """Persist what every job of the document shares; the worker reads the title here."""
        directory = self.directory(document_id)
        directory.mkdir(parents=True, exist_ok=True)
        _atomic_write(directory / "document.json", json.dumps(record, indent=2))

    def load_document(self, document_id: str) -> dict[str, Any] | None:
        try:
            record = json.loads(
                (self.directory(document_id) / "document.json").read_text()
            )
        except (OSError, ValueError, KeyError):
            return None
        return record if isinstance(record, dict) else None

    def save_job(self, job: Job) -> None:
        """Persist what a restart needs to show the job again."""
        document_id = job.meta["document_id"]
        jobs_dir = self._jobs_dir(document_id)
        jobs_dir.mkdir(parents=True, exist_ok=True)
        with job.lock:
            record = {
                "job_id": job.job_id,
                "document_id": document_id,
                "file_name": job.file_name,
                "created_at": job.created_at,
                "status": job.status,
                "progress": job.progress,
                "message": job.message,
                "error": job.error,
                "pages": job.meta.get("pages"),
            }
        _atomic_write(jobs_dir / f"{job.job_id}.json", json.dumps(record, indent=2))

    def load_records(self) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Every stored job as ``(document record, job record)``."""
        records = []
        for directory in self.root.iterdir():
            document = self.load_document(directory.name)
            if document is None:
                continue
            for path in (directory / "jobs").glob("*.json"):
                try:
                    records.append((document, json.loads(path.read_text())))
                except (OSError, ValueError):
                    continue
        return records

    def has_pages(self, document_id: str) -> bool:
        """Whether at least one job has converted pages for the document."""
        try:
            return any((self.directory(document_id) / "parts").glob("*/manifest.json"))
        except KeyError:
            return False

    # -- removal -----------------------------------------------------------

    def delete_job(self, document_id: str, job_id: str) -> bool:
        """Drop one job and its pages; remove the whole document with its last job.

        Returns whether the document is gone.
        """
        jobs_dir = self._jobs_dir(document_id)
        record = jobs_dir / f"{job_id}.json"
        try:
            pages = json.loads(record.read_text()).get("pages")
        except (OSError, ValueError):
            pages = None
        record.unlink(missing_ok=True)
        if pages and not self._range_in_use(document_id, pages):
            shutil.rmtree(
                self.part_manifest_path(document_id, *pages).parent, ignore_errors=True
            )
        if not any(jobs_dir.glob("*.json")):
            self.delete(document_id)
            return True
        return False

    def _range_in_use(self, document_id: str, pages: list[int]) -> bool:
        """Another job of the document owns the same part (a repeated or retried range)."""
        for path in self._jobs_dir(document_id).glob("*.json"):
            try:
                if json.loads(path.read_text()).get("pages") == pages:
                    return True
            except (OSError, ValueError):
                continue
        return False

    def delete(self, document_id: str) -> None:
        shutil.rmtree(self.directory(document_id), ignore_errors=True)

    def load_manifest(self, document_id: str, first: int, end: int) -> Manifest:
        return Manifest.model_validate(
            json.loads(self.part_manifest_path(document_id, first, end).read_text())
        )
