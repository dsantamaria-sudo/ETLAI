"""Process one job: run the pipeline on the uploaded Excel and write its progress as events.

Usage: python -m api.worker jobs/<id>
"""
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from api.jobs import add_event  # noqa: E402
from pipeline.agent import DEFAULT_SKILL_PATHS  # noqa: E402
from pipeline.observability import trace_url  # noqa: E402
from pipeline.runner import run_pipeline  # noqa: E402

PREVIEW_ROWS = 5


def _summary(data: dict) -> dict:
    """What a skill found, small enough for the chat. Rows are sent as counts, never whole."""
    summary = {k: data[k] for k in ("header_row", "data_end_row", "excluded_rows") if k in data}
    for key, name in (("headers", "columns"), ("rows", "row_count")):
        if key in data:
            summary[name] = len(data[key])
    return summary


def main(job_dir: Path) -> None:
    excel = next(p for p in job_dir.glob("*.xlsx"))
    started = last = time.perf_counter()
    steps: list[dict] = []
    link: str | None = None

    def on_update(parent: str | None, node: str, update: dict) -> None:
        nonlocal last, link
        if parent is None:
            now = time.perf_counter()
            step = update["steps"][0]
            steps.append(step)
            add_event(job_dir, {"type": "step", **step, "seconds": now - last, "result": _summary(update["data"])})
            last = now
            link = link or trace_url()
            return
        skill = parent.split("_", 1)[1]
        if node == "try_cache" and not update.get("cache_hit"):
            add_event(job_dir, {"type": "agent", "skill": skill, "reason": update.get("failure_reason")})
        elif node == "check" and not update.get("ok"):
            add_event(job_dir, {"type": "rejected", "skill": skill, "reason": update.get("check_reason")})

    add_event(job_dir, {"type": "started", "skills": [Path(p).name for p in DEFAULT_SKILL_PATHS]})
    try:
        state = run_pipeline(str(excel), DEFAULT_SKILL_PATHS, on_update=on_update)
    except Exception as exc:  # noqa: BLE001 - reported to the user; the traceback is in worker.log
        add_event(job_dir, {"type": "error", "message": str(exc)[:500], "trace_url": link})
        raise
    add_event(
        job_dir,
        {
            "type": "done",
            "output_path": state["output_path"],
            "file_name": Path(state["output_path"]).name,
            "headers": state["headers"],
            "preview": state["rows"][:PREVIEW_ROWS],
            "row_count": len(state["rows"]),
            "llm_steps": sum(s["used_llm"] for s in steps),
            "seconds": time.perf_counter() - started,
            "trace_url": link,
        },
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
