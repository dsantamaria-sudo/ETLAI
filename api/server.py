"""Web API for the demo: upload an Excel, follow its progress, review the result, download the clean file."""
import re
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from api import jobs, settings, usage

STATIC = Path(__file__).parent / "static"
MAX_BYTES = 10 * 1024 * 1024


@asynccontextmanager
async def lifespan(app: FastAPI):
    jobs.start()
    app.state.usage = usage.connect(jobs.JOBS_DIR / "usage.jsonl") if settings.PUBLIC else None
    yield


app = FastAPI(title="ETLAI", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.ALLOWED_HOSTS)


def from_our_page(x_etlai: str | None = Header(default=None)) -> None:
    """Browsers can't send a custom header cross-site without permission, so other web pages can't start jobs here."""
    if x_etlai is None:
        raise HTTPException(403, "Missing X-ETLAI header.")


def job_folder(job_id: uuid.UUID) -> Path:
    folder = jobs.JOBS_DIR / job_id.hex
    if not folder.is_dir():
        raise HTTPException(404, "This job doesn't exist or has been deleted.")
    return folder


class Reply(BaseModel):
    """The user's answer to a review. Same skills as REVIEWABLE_SKILLS in pipeline/utils/nodes.py."""

    action: Literal["export", "fix"]
    skill: Literal["detect_headers", "detect_bottom", "strip_totals", "strip_empty_cols"] | None = None
    text: str = Field(default="", max_length=500)


@app.get("/api/config")
def config() -> dict:
    """What the page needs to know. `fixes_per_file` is null when there is no limit."""
    if not settings.PUBLIC:
        return {"public": False, "fixes_per_file": None}
    return {
        "public": True,
        "files_per_email": settings.FILES_PER_EMAIL,
        "fixes_per_file": settings.FIXES_PER_FILE,
        "email_days": usage.KEEP_DAYS,
        "contact": settings.CONTACT,
    }


@app.post("/api/jobs", status_code=202, dependencies=[Depends(from_our_page)])
def create_job(file: UploadFile, email: str = Form(default="", max_length=200)) -> dict:
    name = Path((file.filename or "").replace("\\", "/")).name
    if not name.lower().endswith(".xlsx"):
        raise HTTPException(415, "Only .xlsx files are supported.")
    content = file.file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(413, f"The file is larger than {MAX_BYTES // 1024 // 1024} MB.")
    file.file.seek(0)
    if not zipfile.is_zipfile(file.file):
        raise HTTPException(415, "The file is not a valid Excel file.")

    job_id = uuid.uuid4()
    if settings.PUBLIC:
        address = usage.normalize(email)
        if address is None:
            raise HTTPException(422, "A valid email is needed to start.")
        try:
            app.state.usage.register(address, job_id.hex)
        except usage.LimitReached as limit:
            raise HTTPException(429, str(limit)) from None

    folder = jobs.JOBS_DIR / job_id.hex
    folder.mkdir(parents=True)
    stem = re.sub(r"[^\w\- ]", "_", Path(name).stem)[:80].strip() or "excel"
    (folder / f"{stem}.xlsx").write_bytes(content)
    jobs.submit(folder)
    return {"id": str(job_id)}


@app.get("/api/jobs/{job_id}")
def job_events(folder: Path = Depends(job_folder), after: int = 0) -> dict:
    """Events from position `after` on. The page polls this until the job stops: finished, or waiting for a reply."""
    events = jobs.read_events(folder)
    # Visitors can't open our Langfuse project, so they don't get the link either.
    hidden = {"output_path", "trace_url"} if settings.PUBLIC else {"output_path"}
    public = [{k: v for k, v in e.items() if k not in hidden} for e in events[max(0, after):]]
    return {"events": public, "stopped": bool(events) and events[-1]["type"] in jobs.FINAL_EVENTS | jobs.PAUSE_EVENTS}


@app.post("/api/jobs/{job_id}/reply", status_code=202, dependencies=[Depends(from_our_page)])
def reply_to_review(answer: Reply, folder: Path = Depends(job_folder)) -> dict:
    if answer.action == "fix" and not (answer.skill and answer.text.strip()):
        raise HTTPException(422, "Say which step is wrong and how to fix it.")
    fields = {"action": "export"} if answer.action == "export" else answer.model_dump()
    try:
        accepted = jobs.reply(folder, fields, max_fixes=settings.FIXES_PER_FILE if settings.PUBLIC else None)
    except jobs.TooManyFixes:
        raise HTTPException(429, f"You have used the {settings.FIXES_PER_FILE} corrections for this file. You can still export it.") from None
    if not accepted:
        raise HTTPException(409, "This job is not waiting for a reply.")
    return {}


@app.get("/api/jobs/{job_id}/file")
def job_file(folder: Path = Depends(job_folder)) -> FileResponse:
    path = jobs.output_file(folder)
    if path is None:
        raise HTTPException(404, "The clean file is not available.")
    return FileResponse(path, filename=path.name)


class FreshStaticFiles(StaticFiles):
    """Browsers must ask whether each file changed, so after an update they never mix old and new ones."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/", FreshStaticFiles(directory=STATIC, html=True), name="static")
