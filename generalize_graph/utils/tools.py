"""Helpers for the generalize graph: test cases and the synthesis prompt."""
import json
from pathlib import Path

from pipeline.execution import list_test_files, load_case_state
from pipeline.utils.tools import abbreviate


def test_cases(skill_dir: str) -> list[dict]:
    return [{"excel_path": str(f), "state": load_case_state(f)} for f in list_test_files(skill_dir)]


def build_synthesis_prompt(instructions: str, solutions: list[dict], failure_info: str | None) -> str:
    # Include both the correct output AND the exploration code so the synthesizer
    # understands what the right answer is and how the LLM arrived at it
    solutions_text = "\n\n".join(
        f"### {Path(sol['file']).name}\n"
        f"Correct output: {json.dumps(abbreviate(sol['output']), default=str)}\n\n"
        f"Exploration code:\n```python\n{sol['code']}\n```"
        for sol in solutions
    )
    prompt = (
        "You are a Python code synthesis expert.\n\n"
        "## Skill description\n\n"
        f"{instructions}\n\n"
        "## Individual solutions\n\n"
        "Each snippet below solves the task for a specific Excel file.\n"
        "Study the patterns across all of them and write ONE generalized script.\n\n"
        f"{solutions_text}\n\n"
    )
    if failure_info:
        prompt += f"## Previous attempt — failures to fix\n\n{failure_info}\n\n"
    prompt += (
        "## Requirements for the generalized solution\n\n"
        "- Single Python script, not a function definition.\n"
        "- Use the variable `excel_path` to reference the file (it is already defined).\n"
        "- Print the final result as JSON to stdout: `print(json.dumps(result))`.\n"
        "- Handle the variety of Excel structures seen in the examples.\n"
        "- Output ONLY the Python code. No markdown fences, no explanations.\n"
    )
    return prompt



def format_failures(failures: list[dict]) -> str:
    return "\n".join(
        f"- {fc['filename']}: output={json.dumps(abbreviate(fc['output']), default=str)}, reason={fc['reason']}" for fc in failures
    )
