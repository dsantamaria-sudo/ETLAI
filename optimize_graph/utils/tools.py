"""Helpers for the optimize graph: evaluation, instruction rewriting, diffs and SKILL.md versioning."""
import difflib
import json
from datetime import datetime, timezone
from pathlib import Path

from pipeline.agent import invoke_step
from pipeline.config import LLM_OPTIONS, MODEL, client
from pipeline.execution import list_test_files, load_case_state
from pipeline.observability import llm_call_kwargs
from pipeline.skill import load_skill, replace_section
from pipeline.utils.tools import abbreviate


def instructions_diff(old: str, new: str) -> str:
    return "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True), new.splitlines(keepends=True), fromfile="current", tofile="proposed"
        )
    )


def save_history(skill_dir: str, instructions: str) -> int:
    """Store the instructions being replaced as optimization/history/v<N>_instructions.md; returns N."""
    history_dir = Path(skill_dir) / "optimization" / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    version = len(list(history_dir.glob("v*_instructions.md"))) + 1
    (history_dir / f"v{version}_instructions.md").write_text(instructions, encoding="utf-8")
    return version


def write_instructions(skill_dir: str, skill_content: str, new_instructions: str) -> None:
    updated = replace_section(skill_content, "Instructions", new_instructions)
    (Path(skill_dir) / "SKILL.md").write_text(updated, encoding="utf-8")


def append_result(skill_dir: str, *, version: int, score: float, passed: int, total: int) -> None:
    entry = {
        "version": version,
        "score": score,
        "passed": passed,
        "total": total,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with (Path(skill_dir) / "optimization" / "results.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def evaluate_skill(skill_path: str) -> dict:
    """Run the skill's step graph (one attempt, no cache) on every test file and score it with its checker.

    Returns {"score", "passed", "total", "failures": [{"filename", "output", "reason"}]}.
    """
    test_files_dir = Path(skill_path) / "optimization" / "test_files"
    if not test_files_dir.exists():
        raise RuntimeError(f"Test files directory not found: {test_files_dir}")
    test_files = list_test_files(skill_path)
    if not test_files:
        raise RuntimeError(f"No .xlsx files found in {test_files_dir}")

    skill_content = load_skill(skill_path)
    passed, failures = 0, []
    for excel_file in test_files:
        output: dict = {}
        try:
            # The step graph already applies the skill's checker; with one attempt the score
            # reflects a single model answer per file.
            result = invoke_step(skill_content, load_case_state(excel_file), skill_path, skip_cache=True)
            output = result.get("output") or {}
            ok, reason = bool(result.get("ok")), result.get("check_reason") or ""
        except Exception as exc:  # noqa: BLE001 - a crashing file counts as a failure, not an abort
            ok, reason = False, str(exc)
        if ok:
            passed += 1
        else:
            failures.append({"filename": excel_file.name, "output": output, "reason": reason})

    total = len(test_files)
    return {"score": passed / total, "passed": passed, "total": total, "failures": failures}


def propose_instructions(current_instructions: str, failures: list[dict]) -> str:
    """Ask the LLM to rewrite the ## Instructions body so the given failures are fixed."""
    failures_text = "\n\n".join(
        f"**File:** {f['filename']}\n**Output:** {json.dumps(abbreviate(f['output']), indent=2, default=str)}\n**Reason:** {f['reason']}"
        for f in failures
    )
    prompt = (
        "You are optimizing the `## Instructions` section of an ETL pipeline skill.\n\n"
        "## Current Instructions\n\n"
        f"{current_instructions}\n\n"
        "## Failures to Fix\n\n"
        "The current instructions failed on the following test cases:\n\n"
        f"{failures_text}\n\n"
        "## Task\n\n"
        "Rewrite the instructions to fix these failures. Rules:\n"
        "- Output ONLY the new instructions text (the body of ## Instructions).\n"
        "- Do NOT include the `## Instructions` header line.\n"
        "- Do NOT add any explanation, notes, or commentary outside the instructions.\n"
        "- Keep the same general structure and intent; only change what is needed to fix the failures.\n"
    )
    response = client.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": prompt}], **LLM_OPTIONS, **llm_call_kwargs("optimize_instructions")
    )
    return response.choices[0].message.content.strip()
