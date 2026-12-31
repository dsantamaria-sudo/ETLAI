"""Jobs: one folder per uploaded Excel, processed one at a time, each in its own process.

When the graph pauses for the review the process ends, so a user who takes their time doesn't block the queue.
The reply starts another process that continues from the checkpoint.

jobs/<id>/<file>.xlsx     the upload
jobs/<id>/events.jsonl    progress, one JSON event per line (written by api/worker.py, read by the API)
jobs/<id>/graph.sqlite    LangGraph checkpoint: the run while it waits for the user's review
jobs/<id>/worker.log      console output of the pipeline

When deployed, api/archive.py keeps a copy of each folder, because the container's disk doesn't survive a restart.
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from api import settings
from api.archive import Archive, log

ROOT = Path(__file__).resolve().parent.parent
JOBS_DIR = ROOT / "jobs"
TIMEOUT_SECONDS = 600
KEEP_SECONDS = 24 * 3600
FINAL_EVENTS = {"done", "error"}
PAUSE_EVENTS = {"review"}

_pending: queue.Queue[Path] = queue.Queue()
_reply_lock = threading.Lock()
_archive: Archive | None = None


def add_event(job_dir: Path, event: dict) -> None:
    line = json.dumps({"time": time.time(), **event}, default=str, ensure_ascii=False)
    with (job_dir / "events.jsonl").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def read_events(job_dir: Path) -> list[dict]:
    path = job_dir / "events.jsonl"
    if not path.exists():
        return []
    # The worker may be in the middle of writing the last line: only complete lines count.
    lines = path.read_text(encoding="utf-8").split("\n")[:-1]
    return [json.loads(line) for line in lines]


def output_file(job_dir: Path) -> Path | None:
    """The clean Excel of a finished job. The path was chosen by model-written code, so it must be inside the job."""
    done = next((e for e in read_events(job_dir) if e["type"] == "done"), None)
    if done is None:
        return None
    path = Path(done["output_path"]).resolve()
    return path if path.is_relative_to(job_dir.resolve()) and path.is_file() else None


def find(job_id: str) -> Path | None:
    """The job's folder, brought back from the archive if the app restarted since."""
    job_dir = JOBS_DIR / job_id
    if job_dir.is_dir() or (_archive is not None and _archive.restore(job_dir)):
        return job_dir
    return None


def submit(job_dir: Path) -> None:
    add_event(job_dir, {"type": "queued"})
    _pending.put(job_dir)


class TooManyFixes(Exception):
    pass


def reply(job_dir: Path, answer: dict, max_fixes: int | None = None) -> bool:
    """Continue a paused job with the user's answer. False if it isn't waiting for one (e.g. a double click)."""
    with _reply_lock:
        events = read_events(job_dir)
        if not events or events[-1]["type"] not in PAUSE_EVENTS:
            return False
        fixes = sum(e["type"] == "reply" and e["action"] == "fix" for e in events)
        if answer["action"] == "fix" and max_fixes is not None and fixes >= max_fixes:
            raise TooManyFixes
        add_event(job_dir, {"type": "reply", **answer})
    _pending.put(job_dir)
    return True


def _run(job_dir: Path) -> None:
    error = "The process ended unexpectedly."
    already = len(read_events(job_dir))
    try:
        with (job_dir / "worker.log").open("a", encoding="utf-8") as log:
            subprocess.run(
                [sys.executable, "-m", "api.worker", str(job_dir)],
                cwd=ROOT,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", **({"ETLAI_LEARN": "0"} if settings.PUBLIC else {})},
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
    except subprocess.TimeoutExpired:
        error = f"The process exceeded the {TIMEOUT_SECONDS // 60}-minute limit."
    # Look at everything this run wrote, not just the last event: a quick user may have replied already.
    if not any(e["type"] in FINAL_EVENTS | PAUSE_EVENTS for e in read_events(job_dir)[already:]):
        add_event(job_dir, {"type": "error", "message": error})


def _loop() -> None:
    while True:
        job_dir = _pending.get()
        try:
            _delete_old_jobs()
            _run(job_dir)
        except Exception as exc:  # noqa: BLE001 - one broken job must not stop the queue
            add_event(job_dir, {"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        if _archive is not None:
            try:
                _archive.save(job_dir)
            except Exception as exc:  # noqa: BLE001 - the job itself is fine
                log.warning("Could not archive job %s: %s", job_dir.name, exc)


def _delete_old_jobs() -> None:
    for old in JOBS_DIR.iterdir():
        if old.is_dir() and time.time() - old.stat().st_mtime > KEEP_SECONDS:
            shutil.rmtree(old, ignore_errors=True)
    if _archive is not None:
        _archive.delete_older_than(KEEP_SECONDS)


def start() -> None:
    """Delete old jobs and start the single worker thread."""
    global _archive
    JOBS_DIR.mkdir(exist_ok=True)
    if settings.PUBLIC and settings.BLOB_ENDPOINT:
        _archive = Archive.connect(settings.BLOB_ENDPOINT)
    _delete_old_jobs()
    threading.Thread(target=_loop, daemon=True, name="etl-jobs").start()
