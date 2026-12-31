"""Execution helpers shared by the graphs: checker loading, code execution, test-case validation."""
import ast
import importlib.util
import json
from pathlib import Path

from .utils.tools import run_python


def _load_checker(skill_path: str):
    checker_path = Path(skill_path) / "checker.py"
    if not checker_path.exists():
        return None
    spec = importlib.util.spec_from_file_location("checker", str(checker_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _extract_json_from_text(text: str) -> dict | None:
    """Return the last JSON dict found anywhere in text (handles debug prints before the result)."""
    decoder = json.JSONDecoder()
    candidates: list[dict] = []
    pos = 0
    while pos < len(text):
        while pos < len(text) and text[pos] in " \t\n\r":
            pos += 1
        if pos >= len(text):
            break
        try:
            obj, pos = decoder.raw_decode(text, pos)
            if isinstance(obj, dict):
                candidates.append(obj)
        except json.JSONDecodeError:
            pos += 1
    return candidates[-1] if candidates else None


def _run_cached_code(code: str, excel_path: str, state: dict | None = None) -> tuple[dict | None, str | None]:
    result = run_python(code, excel_path, state=state, keep_outputs=True)
    if "error" in result:
        return None, result["error"]
    # Prefer stdout: model solutions typically do print(json.dumps(output)).
    # Locals contain all intermediate variables and may shadow intended output keys.
    stdout = result.get("stdout", "").strip()
    if stdout:
        found = _extract_json_from_text(stdout)
        if found is not None:
            return found, None
    return result.get("locals", {}), None


def run_code(code: str, excel_path: str, state: dict | None = None) -> tuple[dict | None, str | None]:
    """Execute a Python snippet against an Excel file. Returns (output, error)."""
    return _run_cached_code(code, excel_path, state=state)


def run_submission(code: str, excel_path: str, state: dict) -> tuple[dict | None, str | None]:
    """Execute the script an agent submitted as its answer. Returns (output, error).

    Stricter than run_code: the result must be printed as JSON, and the script must not hardcode the Excel file,
    because it is going to be saved as solution.py and reused on other files.
    """
    file_name = Path(excel_path).name
    try:
        strings = [n.value for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    except SyntaxError:
        strings = []  # run_python reports the error with its traceback
    if any(file_name in text for text in strings):
        return None, f"The script hardcodes the file name {file_name!r}. Use the `excel_path` variable instead."

    result = run_python(code, excel_path, state=state, keep_outputs=True)
    if "error" in result:
        return None, f"The script raised an error:\n{result['error']}"
    output = _extract_json_from_text(result.get("stdout", ""))
    if output is None:
        return None, "The script did not print a JSON object. Finish with print(json.dumps(result, default=str))."
    return output, None


def strip_code_fences(code: str) -> str:
    """Drop markdown ``` fence lines from model-written code."""
    code = code.strip()
    if code.startswith("```"):
        code = "\n".join(line for line in code.splitlines() if not line.strip().startswith("```")).strip()
    return code


# ---------------------------------------------------------------------------
# Test cases and code validation (shared by the generalize / retrain graphs)
# ---------------------------------------------------------------------------

def list_test_files(skill_dir: str) -> list[Path]:
    """The skill's test files, plus the results that users corrected and accepted in the web demo."""
    folders = (Path(skill_dir) / "optimization" / "test_files", Path(skill_dir) / "corrections")
    return [path for folder in folders for path in sorted(folder.glob("*.xlsx"))]


def load_case_state(excel_file: Path) -> dict:
    """State for a test file: excel_path plus an optional <stem>.state.json with prior-step results."""
    state = {"excel_path": str(excel_file)}
    state_file = excel_file.parent / f"{excel_file.stem}.state.json"
    if state_file.exists():
        try:
            state.update(json.loads(state_file.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            pass
    state["excel_path"] = str(excel_file)
    return state


def validate_code(code: str, cases: list[dict], checker) -> tuple[int, int, list[dict]]:
    """Run code against each case ({"excel_path", "state"}) and check the output.

    Returns (passed, total, failures) where failures are {"filename", "output", "reason"} dicts.
    """
    passed = 0
    failures: list[dict] = []
    for case in cases:
        state = case["state"]
        output, error = run_code(code, case["excel_path"], state=state)
        if error:
            ok, reason, output = False, f"Runtime error: {error}", {}
        elif checker is not None:
            ok, reason = checker.check(output or {}, state)
        else:
            ok, reason = True, ""
        if ok:
            passed += 1
        else:
            failures.append({"filename": Path(case["excel_path"]).name, "output": output or {}, "reason": reason})
    return passed, len(cases), failures
