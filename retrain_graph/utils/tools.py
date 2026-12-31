"""Helpers for the retrain graph: prompt building and validation-case assembly."""
from pathlib import Path

from pipeline.execution import list_test_files, load_case_state
from pipeline.utils.tools import abbreviate


def build_failure_block(failures: list[dict]) -> str:
    parts = []
    for i, f in enumerate(failures, start=1):
        lines = [f"### Failure {i} — {f.get('timestamp')}"]
        if f.get("excel_path"):
            lines.append(f"**File:** {f['excel_path']}")
        if f.get("code_error"):
            lines.append(f"**Code error:**\n```\n{f['code_error']}\n```")
        if f.get("checker_error"):
            lines.append(f"**Checker error:** {f['checker_error']}")
        if f.get("llm_suggestion"):
            lines.append(f"**LLM attempt for this run:**\n```python\n{f['llm_suggestion']}\n```")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def build_retrain_prompt(
    instructions: str, solution: str, baseline: str, failures: list[dict], previous_code: str | None, feedback: str | None
) -> str:
    prompt = (
        "You are fixing a Python script (`solution.py`) used in an ETL pipeline.\n\n"
        "## What the script must do\n\n"
        f"{instructions}\n\n"
        "Row and column indices are 0-based, as in `pd.read_excel(excel_path, header=None)`. "
        "User comments may mention Excel rows, which start at 1.\n\n"
        "## Current solution.py\n\n"
        f"```python\n{solution}\n```\n\n"
        "## How it does on the validation files\n\n"
        f"{baseline}\n\n"
        "## Real-world failures\n\n"
        "This script produced the following errors during actual pipeline runs:\n\n"
        f"{build_failure_block(failures)}\n\n"
    )
    if previous_code and feedback:
        prompt += (
            "## Your previous rewrite failed validation\n\n"
            f"```python\n{previous_code}\n```\n\n"
            f"{feedback}\n\n"
        )
    prompt += (
        "## Task\n\n"
        "Rewrite `solution.py` to fix these failures. Rules:\n"
        "- Output ONLY the raw Python code, no markdown fences, no explanation.\n"
        "- Keep the same general logic; only change what is needed to fix the failures.\n"
        "- Fix the cause with a rule that follows from the instructions, not a special case for one file.\n"
        "- The script must use `excel_path` (already defined) and the `state` dict, and print a JSON result to stdout.\n"
        "- Every validation file must pass, including the ones that pass today: check your change against them.\n"
    )
    return prompt



def build_validation_cases(skill_dir: str, failure_records: list[dict]) -> list[dict]:
    """Test files (with their .state.json) plus every failing file still on disk (with its recorded state)."""
    cases: dict[str, dict] = {}
    for excel_file in list_test_files(skill_dir):
        cases[str(excel_file.resolve())] = {"excel_path": str(excel_file), "state": load_case_state(excel_file)}
    for record in failure_records:
        path = record.get("excel_path")
        if not path or not Path(path).exists() or str(Path(path).resolve()) in cases:
            continue
        state = dict(record.get("state") or {})
        state["excel_path"] = path
        cases[str(Path(path).resolve())] = {"excel_path": path, "state": state}
    return list(cases.values())


def format_validation_failures(failures: list[dict]) -> str:
    return "\n".join(f"- {f['filename']}: output={abbreviate(f['output'])}, reason={f['reason']}" for f in failures)
