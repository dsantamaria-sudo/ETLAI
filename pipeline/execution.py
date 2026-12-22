"""Execution helpers shared by the step graph: checker loading, JSON parsing, code execution."""
import importlib.util
import json
import re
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


def _parse_json_response(raw: str) -> dict:
    """Parse a JSON dict from model output that may contain multiple concatenated objects."""
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)
    raw = re.sub(r"```(?:json)?\s*([\s\S]*?)```", r"\1", raw)
    raw = raw.strip()

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    pos, candidates = 0, []
    while pos < len(raw):
        while pos < len(raw) and raw[pos] in " \t\n\r":
            pos += 1
        if pos >= len(raw):
            break
        try:
            obj, pos = decoder.raw_decode(raw, pos)
            if isinstance(obj, dict):
                candidates.append(obj)
        except json.JSONDecodeError:
            pos += 1

    non_code = [c for c in candidates if set(c.keys()) != {"code"}]
    if non_code:
        return non_code[-1]
    if candidates:
        return candidates[-1]
    raise RuntimeError(f"Model returned malformed JSON: {raw!r}")


def _extract_last_code(messages: list) -> str | None:
    last_code = None
    for msg in messages:
        tool_calls = None
        if hasattr(msg, "tool_calls"):
            tool_calls = msg.tool_calls
        elif isinstance(msg, dict):
            tool_calls = msg.get("tool_calls")

        if not tool_calls:
            continue
        for tc in tool_calls:
            if hasattr(tc, "function"):
                name = tc.function.name
                args_str = tc.function.arguments
            else:
                name = tc.get("function", {}).get("name")
                args_str = tc.get("function", {}).get("arguments", "{}")
            if name == "run_python":
                try:
                    last_code = json.loads(args_str).get("code")
                except (json.JSONDecodeError, AttributeError):
                    pass
    return last_code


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
    result_str = run_python(code, excel_path, state=state)
    result = json.loads(result_str)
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
    return sorted((Path(skill_dir) / "optimization" / "test_files").glob("*.xlsx"))


def load_case_state(excel_file: Path) -> dict:
    """State for a test file: excel_path plus an optional <stem>.state.json with prior-step results."""
    state = {"excel_path": str(excel_file)}
    state_file = excel_file.parent / f"{excel_file.stem}.state.json"
    if state_file.exists():
        try:
            state.update(json.loads(state_file.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            pass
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
