"""Copies of the job folders in Azure Blob Storage.

The container's disk is empty after every restart, and Azure stops the app when nobody uses it. Each job is saved when
its process ends (waiting for the user, or finished) and brought back when someone asks for it again.
"""
import io
import json
import logging
import shutil
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("uvicorn.error")


class Archive:
    def __init__(self, container) -> None:
        self.container = container  # azure.storage.blob.ContainerClient
        self._lock = threading.Lock()

    @classmethod
    def connect(cls, endpoint: str) -> "Archive | None":
        """None if storage can't be used: the demo still works, but jobs don't survive a restart."""
        from azure.core.exceptions import AzureError, ResourceExistsError
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient

        container = BlobServiceClient(endpoint, credential=DefaultAzureCredential()).get_container_client("jobs")
        try:
            container.create_container()
        except ResourceExistsError:
            pass
        except AzureError as exc:
            log.warning("Jobs won't survive a restart, no access to Blob Storage: %s", str(exc).splitlines()[0])
            return None
        return cls(container)

    def save(self, job_dir: Path) -> None:
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
            for path in job_dir.iterdir():
                if path.is_file():
                    z.write(path, path.name)
        self.container.upload_blob(f"{job_dir.name}.zip", data.getvalue(), overwrite=True)

    def restore(self, job_dir: Path) -> bool:
        """Bring a job folder back. False if there is no copy."""
        from azure.core.exceptions import ResourceNotFoundError

        with self._lock:
            if job_dir.is_dir():
                return True  # another request restored it meanwhile
            try:
                data = self.container.download_blob(f"{job_dir.name}.zip").readall()
            except ResourceNotFoundError:
                return False
            partial = job_dir.with_name(f"{job_dir.name}.partial")
            shutil.rmtree(partial, ignore_errors=True)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                z.extractall(partial)
            _forget_unanswered_reply(partial / "events.jsonl")
            partial.rename(job_dir)
            return True

    def delete_older_than(self, seconds: float) -> None:
        limit = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        for blob in self.container.list_blobs():
            if blob.last_modified < limit:
                self.container.delete_blob(blob.name)


def _forget_unanswered_reply(events: Path) -> None:
    """If the app stopped right after a reply, go back to the question so the user can answer again."""
    lines = events.read_text(encoding="utf-8").splitlines()
    while lines and json.loads(lines[-1])["type"] == "reply":
        lines.pop()
    events.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
