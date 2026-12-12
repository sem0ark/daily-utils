from pathlib import Path
from typing import Any

from backend.jobs import Job, JobRejected


class BaseProcessor:
    """Defaults for the lifecycle every local processor shares."""

    max_parallel_processes = 1
    queued = True  # False: process() runs inline while the job is created
    ephemeral = False  # True: DELETE removes the job even while it is active

    async def process(self, job: Job, file_path: Path | None) -> None:
        """Process one uploaded file, or run a JSON job when there is no file."""
        raise NotImplementedError

    def validate_upload(self, job: Job, file_path: Path) -> None:
        """Reject a bad upload before it is queued by raising JobRejected."""

    def validate_params(self, job: Job) -> None:
        """Reject a bad JSON job (``job.params``) before it is queued by raising JobRejected."""

    def refresh(self, job: Job) -> None:
        """Bring a live job's status fields up to date before they are reported."""

    async def update(self, job: Job, params: dict[str, Any]) -> None:
        """Apply new parameters to a running job."""
        raise JobRejected(405, "Job parameters cannot be changed")

    async def cancel(self, job: Job) -> None:
        """Stop the work of an active job."""

    async def purge(self, job: Job) -> None:
        """Delete everything a finished job left behind."""
        for path in job.result_paths:
            path.unlink(missing_ok=True)

    def restore(self) -> list[Job]:
        """Return jobs that survived a restart."""
        return []

    def resolve_file(self, job: Job, file_name: str) -> Path | None:
        """Return the readable result file with this name, if any."""
        if job.status != "completed":
            raise JobRejected(409, "Job not completed")
        return next((path for path in job.result_paths if path.name == file_name), None)

    def health(self) -> dict[str, Any]:
        """Return availability details for ``GET /health``."""
        return {}

    async def stop(self) -> None:
        """Release dependencies owned by the processor."""
