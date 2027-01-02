"""Where jobs wait and live.

LocalBackend   folders in jobs/ and a queue in memory, worked on by a thread of the API.
AzureBackend   Blob Storage and a Storage Queue. Nothing is kept on the container's disk, so jobs survive restarts, and
               the work can be done by another container (api/consumer.py) that Azure starts when there are messages.
"""
import io
import logging
import queue
import shutil
import threading
import time
import zipfile
from pathlib import Path

from api import jobs, settings

log = logging.getLogger("uvicorn.error")
KEEP_SECONDS = 24 * 3600


class LocalBackend:
    def __init__(self) -> None:
        self._pending: queue.Queue[Path] = queue.Queue()
        self._lock = threading.Lock()

    def start(self) -> None:
        jobs.JOBS_DIR.mkdir(exist_ok=True)
        threading.Thread(target=self._work, daemon=True, name="etl-jobs").start()

    def submit(self, job_id: str, file_name: str, content: bytes) -> None:
        job_dir = jobs.JOBS_DIR / job_id
        jobs.create(job_dir, file_name, content)
        self._pending.put(job_dir)

    def events(self, job_id: str) -> list[dict] | None:
        job_dir = jobs.JOBS_DIR / job_id
        return jobs.read_events(job_dir) if job_dir.is_dir() else None

    def reply(self, job_id: str, answer: dict, max_fixes: int | None = None) -> bool:
        """Continue a paused job. False if it isn't waiting for a reply (e.g. a double click)."""
        job_dir = jobs.JOBS_DIR / job_id
        with self._lock:
            if not jobs.accepts(jobs.read_events(job_dir), answer, max_fixes):
                return False
            jobs.add_event(job_dir, {"type": "reply", **answer})
        self._pending.put(job_dir)
        return True

    def output(self, job_id: str) -> tuple[str, bytes] | None:
        """Name and content of the clean Excel."""
        name = jobs.output_name(self.events(job_id) or [])
        path = jobs.JOBS_DIR / job_id / (name or "")
        return (name, path.read_bytes()) if name and path.is_file() else None

    def _work(self) -> None:
        while True:
            self._delete_old()
            job_dir = self._pending.get()
            try:
                jobs.run(job_dir)
            except Exception as exc:  # noqa: BLE001 - one broken job must not stop the queue
                jobs.add_event(job_dir, {"type": "error", "message": f"{type(exc).__name__}: {exc}"})

    def _delete_old(self) -> None:
        for old in jobs.JOBS_DIR.iterdir():
            if old.is_dir() and time.time() - old.stat().st_mtime > KEEP_SECONDS:
                shutil.rmtree(old, ignore_errors=True)


class AzureBackend:
    """Blobs: <id>/events.jsonl (what the page polls) and <id>/job.zip (the folder). Queue messages: the job id.

    The events blob has a single writer at any time: the consumer until it publishes a stop event, then the API when
    the user replies. The zip is saved before the stop event is published, so a reply always finds it.
    """

    MAX_TRIES = 2
    HIDDEN_SECONDS = jobs.TIMEOUT_SECONDS + 120  # a message comes back to the queue if its consumer dies

    def __init__(self, container, messages, work_here: bool) -> None:
        self.container = container  # azure.storage.blob.ContainerClient
        self.messages = messages  # azure.storage.queue.QueueClient
        self.work_here = work_here

    @classmethod
    def connect(cls, work_here: bool) -> "AzureBackend":
        """Fails if the identity has no access, so a bad deployment never replaces the one that works."""
        from azure.core.exceptions import ResourceExistsError
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient
        from azure.storage.queue import QueueClient

        credential = DefaultAzureCredential()
        container = BlobServiceClient(settings.BLOB_ENDPOINT, credential=credential).get_container_client("jobs")
        messages = QueueClient(settings.QUEUE_ENDPOINT, "jobs", credential=credential)
        for create in (container.create_container, messages.create_queue):
            try:
                create()
            except ResourceExistsError:
                pass
        return cls(container, messages, work_here)

    def start(self) -> None:
        jobs.JOBS_DIR.mkdir(exist_ok=True)
        if self.work_here:
            threading.Thread(target=self.work, daemon=True, name="etl-jobs").start()

    def submit(self, job_id: str, file_name: str, content: bytes) -> None:
        job_dir = jobs.JOBS_DIR / f"upload-{job_id}"
        try:
            jobs.create(job_dir, file_name, content)
            self._save(job_id, job_dir)
            self._publish(job_id, (job_dir / "events.jsonl").read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)
        self.messages.send_message(job_id)

    def events(self, job_id: str) -> list[dict] | None:
        text, _ = self._events_text(job_id)
        return None if text is None else jobs.parse_events(text)

    def reply(self, job_id: str, answer: dict, max_fixes: int | None = None) -> bool:
        from azure.core import MatchConditions
        from azure.core.exceptions import ResourceModifiedError

        text, etag = self._events_text(job_id)
        if text is None or not jobs.accepts(jobs.parse_events(text), answer, max_fixes):
            return False
        try:
            new_text = text + jobs.to_line({"type": "reply", **answer})
            self._publish(job_id, new_text, etag=etag, match_condition=MatchConditions.IfNotModified)
        except ResourceModifiedError:
            return False  # another reply arrived first
        try:
            self.messages.send_message(job_id)
        except Exception:
            self._publish(job_id, text)  # back to the question, so the user can try again
            raise
        return True

    def output(self, job_id: str) -> tuple[str, bytes] | None:
        name = jobs.output_name(self.events(job_id) or [])
        if name is None:
            return None
        with zipfile.ZipFile(io.BytesIO(self._download(f"{job_id}/job.zip")[0])) as z:
            return (name, z.read(name)) if name in z.namelist() else None

    def work(self) -> None:
        while True:
            try:
                if not self.work_on_next():
                    time.sleep(1)
            except Exception:  # noqa: BLE001 - e.g. storage not answering; the message comes back by itself
                log.exception("The consumer failed, it will try again")
                time.sleep(5)

    def work_on_next(self) -> bool:
        """Take one message and run its job until it pauses or finishes. False if the queue is empty."""
        message = self.messages.receive_message(visibility_timeout=self.HIDDEN_SECONDS)
        if message is None:
            return False
        job_id = message.content
        events = self.events(job_id)
        if events:
            # Forget what an interrupted run left behind and start again from the upload or the reply.
            start = max(i for i, e in enumerate(events) if e["type"] in jobs.START_EVENTS)
            if not any(e["type"] in jobs.STOP_EVENTS for e in events[start:]):
                self._run(job_id, events[: start + 1], tries=message.dequeue_count)
        self.messages.delete_message(message)
        return True

    def _run(self, job_id: str, events: list[dict], tries: int) -> None:
        text = "".join(jobs.to_line(e) for e in events)
        if tries > self.MAX_TRIES:
            self._publish(job_id, text + jobs.to_line({"type": "error", "message": "The process was interrupted."}))
            return
        job_dir = jobs.JOBS_DIR / job_id
        shutil.rmtree(job_dir, ignore_errors=True)
        try:
            with zipfile.ZipFile(io.BytesIO(self._download(f"{job_id}/job.zip")[0])) as z:
                z.extractall(job_dir)
            (job_dir / "events.jsonl").write_text(text, encoding="utf-8", newline="\n")
            self._publish(job_id, text)

            process = threading.Thread(target=jobs.run, args=(job_dir,), daemon=True)
            process.start()
            published = len(events)
            while process.is_alive():
                process.join(0.4)
                now = jobs.read_events(job_dir)
                while now and now[-1]["type"] in jobs.STOP_EVENTS:
                    now.pop()  # only once the folder is saved
                if len(now) > published:
                    self._publish(job_id, "".join(jobs.to_line(e) for e in now))
                    published = len(now)
            self._save(job_id, job_dir)
            self._publish(job_id, (job_dir / "events.jsonl").read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _download(self, name: str) -> tuple[bytes, str]:
        blob = self.container.download_blob(name)
        return blob.readall(), blob.properties.etag

    def _events_text(self, job_id: str) -> tuple[str | None, str | None]:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            data, etag = self._download(f"{job_id}/events.jsonl")
        except ResourceNotFoundError:
            return None, None
        return data.decode("utf-8"), etag

    def _publish(self, job_id: str, text: str, **conditions) -> None:
        self.container.upload_blob(f"{job_id}/events.jsonl", text.encode("utf-8"), overwrite=True, **conditions)

    def _save(self, job_id: str, job_dir: Path) -> None:
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
            for path in job_dir.iterdir():
                if path.is_file() and path.name != "worker.log":
                    z.write(path, path.name)
        self.container.upload_blob(f"{job_id}/job.zip", data.getvalue(), overwrite=True)


def connect() -> LocalBackend | AzureBackend:
    return AzureBackend.connect(work_here=not settings.SEPARATE_WORKER) if settings.BLOB_ENDPOINT else LocalBackend()
