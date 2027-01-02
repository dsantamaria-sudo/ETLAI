"""One job: a folder per uploaded Excel, and the process that works on it.

When the graph pauses for the review the process ends, so a user who takes their time doesn't block the queue.
The reply starts another process that continues from the checkpoint. api/backend.py decides where jobs wait and live.

jobs/<id>/<file>.xlsx     the upload
jobs/<id>/events.jsonl    progress, one JSON event per line (written by api/worker.py, read by the API)
jobs/<id>/graph.sqlite    LangGraph checkpoint: the run while it waits for the user's review
jobs/<id>/worker.log      console output of the pipeline
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from api import settings

ROOT = Path(__file__).resolve().parent.parent
JOBS_DIR = ROOT / "jobs"
TIMEOUT_SECONDS = 600
START_EVENTS = {"queued", "reply"}  # a run begins after one of these...
STOP_EVENTS = {"review", "done", "error"}  # ...and ends with one of these


class TooManyFixes(Exception):
    pass


def create(job_dir: Path, file_name: str, content: bytes) -> None:
    job_dir.mkdir(parents=True)
    stem = re.sub(r"[^\w\- ]", "_", Path(file_name).stem)[:80].strip() or "excel"
    (job_dir / f"{stem}.xlsx").write_bytes(content)
    add_event(job_dir, {"type": "queued"})


def to_line(event: dict) -> str:
    return json.dumps({"time": time.time(), **event}, default=str, ensure_ascii=False) + "\n"


def parse_events(text: str) -> list[dict]:
    # The last line may be half written: only complete ones count.
    return [json.loads(line) for line in text.split("\n")[:-1]]


def add_event(job_dir: Path, event: dict) -> None:
    with (job_dir / "events.jsonl").open("a", encoding="utf-8", newline="\n") as f:
        f.write(to_line(event))


def read_events(job_dir: Path) -> list[dict]:
    path = job_dir / "events.jsonl"
    return parse_events(path.read_text(encoding="utf-8")) if path.exists() else []


def output_name(events: list[dict]) -> str | None:
    """File name of the clean Excel in the job's folder, if the job has finished."""
    done = next((e for e in events if e["type"] == "done"), None)
    return Path(done["output_path"]).name if done else None


def accepts(events: list[dict], answer: dict, max_fixes: int | None) -> bool:
    """Whether the job is waiting for this answer. Raises TooManyFixes."""
    if not events or events[-1]["type"] != "review":
        return False
    fixes = sum(e["type"] == "reply" and e["action"] == "fix" for e in events)
    if answer["action"] == "fix" and max_fixes is not None and fixes >= max_fixes:
        raise TooManyFixes
    return True


def run(job_dir: Path) -> None:
    """Work on the job until the graph pauses or finishes. Always leaves a stop event."""
    error = "The process ended unexpectedly."
    already = len(read_events(job_dir))
    public = {"ETLAI_LEARN": "0", "ETLAI_TRACE_CONTENT": "0"} if settings.PUBLIC else {}
    try:
        with (job_dir / "worker.log").open("a", encoding="utf-8") as log:
            subprocess.run(
                [sys.executable, "-m", "api.worker", str(job_dir)],
                cwd=ROOT,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", **public},
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
    except subprocess.TimeoutExpired:
        error = f"The process exceeded the {TIMEOUT_SECONDS // 60}-minute limit."
    # Look at everything this run wrote, not just the last event: a quick user may have replied already.
    if not any(e["type"] in STOP_EVENTS for e in read_events(job_dir)[already:]):
        add_event(job_dir, {"type": "error", "message": error})
