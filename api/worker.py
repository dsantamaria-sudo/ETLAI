"""Process one job until the graph needs the user or finishes, writing its progress as events.

Usage: python -m api.worker jobs/<id>
"""
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from langgraph.checkpoint.sqlite import SqliteSaver  # noqa: E402

from api.jobs import add_event, read_events  # noqa: E402
from pipeline.agent import DEFAULT_SKILL_PATHS  # noqa: E402
from pipeline.observability import trace_url  # noqa: E402
from pipeline.runner import run_reviewed  # noqa: E402

PREVIEW_ROWS = 5


def _summary(data: dict) -> dict:
    """What a skill found, small enough for the chat. Rows are sent as counts, never whole."""
    summary = {k: data[k] for k in ("header_row", "data_end_row", "excluded_rows") if k in data}
    for key, name in (("headers", "columns"), ("rows", "row_count")):
        if key in data:
            summary[name] = len(data[key])
    return summary


def main(job_dir: Path) -> None:
    excel = next(p for p in job_dir.glob("*.xlsx") if not p.stem.endswith("_clean"))
    last_event = read_events(job_dir)[-1]
    reply = {k: last_event[k] for k in ("action", "skill", "text") if k in last_event} if last_event["type"] == "reply" else None
    last = time.perf_counter()
    link: str | None = None

    def on_update(parent: str | None, node: str, update: dict) -> None:
        nonlocal last, link
        link = link or trace_url()
        if parent is None:
            now = time.perf_counter()
            if "steps" in update:  # a skill; review and save_corrections have nothing to report
                step = update["steps"][0]
                add_event(job_dir, {"type": "step", **step, "seconds": now - last, "result": _summary(update["data"])})
            last = now
            return
        skill = parent.split("_", 1)[1]
        if node == "try_cache" and not update.get("cache_hit"):
            add_event(job_dir, {"type": "agent", "skill": skill, "reason": update.get("failure_reason")})
        elif node == "check" and not update.get("ok"):
            add_event(job_dir, {"type": "rejected", "skill": skill, "reason": update.get("check_reason")})

    if reply is None:
        add_event(job_dir, {"type": "started", "skills": [Path(p).name for p in DEFAULT_SKILL_PATHS]})
    try:
        with SqliteSaver.from_conn_string(str(job_dir / "graph.sqlite")) as checkpointer:
            state, question = run_reviewed(
                str(excel), DEFAULT_SKILL_PATHS, checkpointer, thread_id=job_dir.name, reply=reply, on_update=on_update
            )
    except Exception as exc:  # noqa: BLE001 - reported to the user; the traceback is in worker.log
        add_event(job_dir, {"type": "error", "message": str(exc)[:500], "trace_url": link})
        raise
    if question is not None:
        add_event(job_dir, {"type": "review", **question, "trace_url": link})
        return

    steps = [e for e in read_events(job_dir) if e["type"] == "step"]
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
            "seconds": sum(s["seconds"] for s in steps),
            "trace_url": link,
        },
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
