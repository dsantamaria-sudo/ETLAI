"""Measure each skill against its labelled test files: the learned solution.py vs. the LLM agent.

The agent gets a single attempt and no cache, so the ground truth can't leak through retry hints.
"""
import time
from pathlib import Path

from pipeline.agent import invoke_step
from pipeline.execution import _load_checker, list_test_files, load_case_state, run_code
from pipeline.llm import usage_snapshot
from pipeline.skill import load_skill

SOLVERS = ("code", "llm")


def labelled_files(skill_path: str) -> list[Path]:
    return [f for f in list_test_files(skill_path) if f.with_suffix(".expected.json").exists()]


def _solve_with_code(skill_path: str, state: dict) -> tuple[bool, str]:
    code = (Path(skill_path) / "solution.py").read_text(encoding="utf-8")
    output, error = run_code(code, state["excel_path"], state=state)
    if error:
        return False, error.strip().splitlines()[-1]
    return _load_checker(skill_path).check(output or {}, state)


def _solve_with_llm(skill_path: str, state: dict) -> tuple[bool, str]:
    result = invoke_step(load_skill(skill_path), state, skill_path, skip_cache=True, max_attempts=1)
    return bool(result.get("ok")), result.get("check_reason") or ""


def evaluate_solver(skill_path: str, solver: str, files: list[Path]) -> dict:
    """Run one solver on the files. Returns accuracy, tokens, time and the list of failures."""
    solve = {"code": _solve_with_code, "llm": _solve_with_llm}[solver]
    before, start = usage_snapshot(), time.perf_counter()
    failures = []
    for excel_file in files:
        try:
            ok, reason = solve(skill_path, load_case_state(excel_file))
        except Exception as exc:  # noqa: BLE001 - a crashing file counts as a failure, not an abort
            ok, reason = False, f"{type(exc).__name__}: {exc}"
        if not ok:
            failures.append({"file": excel_file.name, "reason": reason})
    after = usage_snapshot()
    return {
        "skill": Path(skill_path).name,
        "solver": solver,
        "files": len(files),
        "correct": len(files) - len(failures),
        **{k: after[k] - before[k] for k in after},
        "seconds": time.perf_counter() - start,
        "failures": failures,
    }
