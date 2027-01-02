"""Web API for the demo: upload an Excel, follow its progress, review the result, download the clean file."""
import uuid
import zipfile
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from api import backend, jobs, samples, settings, usage

STATIC = Path(__file__).parent / "static"
MAX_BYTES = 10 * 1024 * 1024


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.backend = backend.connect()
    app.state.backend.start()
    app.state.usage = usage.connect(jobs.JOBS_DIR / "usage.jsonl") if settings.PUBLIC else None
    yield


app = FastAPI(title="ETLAI", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.ALLOWED_HOSTS)


def from_our_page(x_etlai: str | None = Header(default=None)) -> None:
    """Browsers can't send a custom header cross-site without permission, so other web pages can't start jobs here."""
    if x_etlai is None:
        raise HTTPException(403, "Missing X-ETLAI header.")


def job_events(job_id: uuid.UUID) -> list[dict]:
    events = app.state.backend.events(job_id.hex)
    if events is None:
        raise HTTPException(404, "This job doesn't exist or has been deleted.")
    return events


def counted(kind: str, email: str = ""):
    """Limits only exist in public mode."""
    return app.state.usage.count(kind, email) if settings.PUBLIC else nullcontext()


@app.exception_handler(usage.LimitReached)
def limit_reached(_, exc: usage.LimitReached) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=429)


class Reply(BaseModel):
    """The user's answer to a review. Same skills as REVIEWABLE_SKILLS in pipeline/utils/nodes.py."""

    action: Literal["export", "fix"]
    skill: Literal["detect_headers", "detect_bottom", "strip_totals", "strip_empty_cols"] | None = None
    text: str = Field(default="", max_length=500)


@app.get("/api/config")
def config() -> dict:
    """What the page needs to know. `fixes_per_file` is null when there is no limit."""
    if not settings.PUBLIC:
        return {"public": False, "fixes_per_file": None, "samples": samples.SAMPLES}
    return {
        "public": True,
        "files_per_email": settings.FILES_PER_EMAIL,
        "fixes_per_file": settings.FIXES_PER_FILE,
        "email_days": usage.KEEP_DAYS,
        "contact": settings.CONTACT,
        "samples": samples.SAMPLES,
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

    address = usage.normalize(email)
    if settings.PUBLIC and address is None:
        raise HTTPException(422, "A valid email is needed to start.")
    with counted("file", address or ""):
        return start_job(name, content)


@app.post("/api/samples/{name}", status_code=202, dependencies=[Depends(from_our_page)])
def try_sample(name: str) -> dict:
    content = samples.read(name)
    if content is None:
        raise HTTPException(404, "There is no such sample.")
    with counted("sample"):
        return start_job(name, content)


def start_job(name: str, content: bytes) -> dict:
    job_id = uuid.uuid4()
    app.state.backend.submit(job_id.hex, name, content)
    return {"id": str(job_id)}


@app.get("/api/jobs/{job_id}")
def get_events(events: list[dict] = Depends(job_events), after: int = 0) -> dict:
    """Events from position `after` on. The page polls this until the job stops: finished, or waiting for a reply."""
    # Visitors can't open our Langfuse project, so they don't get the link either.
    hidden = {"output_path", "trace_url"} if settings.PUBLIC else {"output_path"}
    public = [{k: v for k, v in e.items() if k not in hidden} for e in events[max(0, after):]]
    return {"events": public, "stopped": bool(events) and events[-1]["type"] in jobs.STOP_EVENTS}


@app.post("/api/jobs/{job_id}/reply", status_code=202, dependencies=[Depends(from_our_page), Depends(job_events)])
def reply_to_review(job_id: uuid.UUID, answer: Reply) -> dict:
    if answer.action == "fix" and not (answer.skill and answer.text.strip()):
        raise HTTPException(422, "Say which step is wrong and how to fix it.")
    fields = {"action": "export"} if answer.action == "export" else answer.model_dump()
    max_fixes = settings.FIXES_PER_FILE if settings.PUBLIC else None
    try:
        with counted("fix") if answer.action == "fix" else nullcontext():
            if not app.state.backend.reply(job_id.hex, fields, max_fixes):
                raise HTTPException(409, "This job is not waiting for a reply.")
    except jobs.TooManyFixes:
        raise HTTPException(429, f"You have used the {max_fixes} corrections for this file. You can still export it.") from None
    return {}


@app.get("/api/jobs/{job_id}/file")
def get_file(job_id: uuid.UUID) -> Response:
    found = app.state.backend.output(job_id.hex)
    if found is None:
        raise HTTPException(404, "The clean file is not available.")
    name, content = found
    headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"}
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers=headers)


class FreshStaticFiles(StaticFiles):
    """Browsers must ask whether each file changed, so after an update they never mix old and new ones."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/", FreshStaticFiles(directory=STATIC, html=True), name="static")
