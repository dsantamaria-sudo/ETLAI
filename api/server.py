"""Web API for the demo: upload an Excel, follow its progress, review the result, download the clean file."""
import re
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from api import jobs

STATIC = Path(__file__).parent / "static"
MAX_BYTES = 10 * 1024 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    jobs.start()
    yield


app = FastAPI(title="ETLAI", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


def from_our_page(x_etlai: str | None = Header(default=None)) -> None:
    """Browsers can't send a custom header cross-site without permission, so other web pages can't start jobs here."""
    if x_etlai is None:
        raise HTTPException(403, "Falta la cabecera X-ETLAI.")


def job_folder(job_id: uuid.UUID) -> Path:
    folder = jobs.JOBS_DIR / job_id.hex
    if not folder.is_dir():
        raise HTTPException(404, "Ese trabajo no existe o ya se ha borrado.")
    return folder


class Reply(BaseModel):
    """The user's answer to a review. Same skills as REVIEWABLE_SKILLS in pipeline/utils/nodes.py."""

    action: Literal["export", "fix"]
    skill: Literal["detect_headers", "detect_bottom", "strip_totals", "strip_empty_cols"] | None = None
    text: str = Field(default="", max_length=500)


@app.post("/api/jobs", status_code=202, dependencies=[Depends(from_our_page)])
def create_job(file: UploadFile) -> dict:
    name = Path((file.filename or "").replace("\\", "/")).name
    if not name.lower().endswith(".xlsx"):
        raise HTTPException(415, "Solo se admiten ficheros .xlsx.")
    content = file.file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(413, f"El fichero supera los {MAX_BYTES // 1024 // 1024} MB.")
    file.file.seek(0)
    if not zipfile.is_zipfile(file.file):
        raise HTTPException(415, "El fichero no es un Excel válido.")

    job_id = uuid.uuid4()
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
    public = [{k: v for k, v in e.items() if k != "output_path"} for e in events[max(0, after):]]
    return {"events": public, "stopped": bool(events) and events[-1]["type"] in jobs.FINAL_EVENTS | jobs.PAUSE_EVENTS}


@app.post("/api/jobs/{job_id}/reply", status_code=202, dependencies=[Depends(from_our_page)])
def reply_to_review(answer: Reply, folder: Path = Depends(job_folder)) -> dict:
    if answer.action == "fix" and not (answer.skill and answer.text.strip()):
        raise HTTPException(422, "Indica el paso y qué hay que corregir.")
    fields = {"action": "export"} if answer.action == "export" else answer.model_dump()
    if not jobs.reply(folder, fields):
        raise HTTPException(409, "Este trabajo no está esperando una respuesta.")
    return {}


@app.get("/api/jobs/{job_id}/file")
def job_file(folder: Path = Depends(job_folder)) -> FileResponse:
    path = jobs.output_file(folder)
    if path is None:
        raise HTTPException(404, "El Excel limpio no está disponible.")
    return FileResponse(path, filename=path.name)


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
