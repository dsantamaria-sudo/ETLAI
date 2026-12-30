import copy
import io
import json as _json
import re as _re
import sys
import traceback
from pathlib import Path
from types import ModuleType

import openpyxl
import pandas as pd
from rich.console import Console
from rich.markup import escape as markup_escape
from rich.syntax import Syntax

console = Console()


def _code_tool(name: str, description: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
        },
    }


SUBMIT_TOOL = "submit_solution"

TOOLS = [
    _code_tool(
        "run_python",
        "Explore: runs Python code with `excel_path` and `state` defined and returns what it prints. "
        "Long output is truncated, so print summaries. Nothing is kept between calls.",
    ),
    _code_tool(
        SUBMIT_TOOL,
        "Deliver the final answer as a self-contained Python script. It runs in a fresh namespace with `excel_path` "
        "and `state` defined and must print the complete result as one JSON object.",
    ),
]

# Limits for what is shown to the model and in the console. The data itself is never cut.
MAX_VALUE_CHARS = 2000
MAX_STDOUT_CHARS = 4000


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = limit * 3 // 4
    return f"{text[:head]}\n... [{len(text) - limit} characters omitted] ...\n{text[-(limit - head):]}"


def abbreviate(value):
    """Copy of value where big lists/strings are replaced by a short description (for prompts and logs)."""
    if isinstance(value, dict):
        return {k: abbreviate(v) for k, v in value.items()}
    text = _json.dumps(value, default=str, ensure_ascii=False)
    if len(text) <= MAX_VALUE_CHARS:
        return value
    if isinstance(value, list):
        first = _json.dumps(value[:3], default=str, ensure_ascii=False)
        return f"<list of {len(value)} items; first 3: {truncate(first, MAX_VALUE_CHARS)}>"
    return truncate(text, MAX_VALUE_CHARS)


def _clean_code(code: str) -> str:
    """Remove <think> blocks and extract the last markdown code block if present."""
    code = _re.sub(r"<think>.*?</think>", "", code, flags=_re.DOTALL)
    blocks = _re.findall(r"```(?:python)?\s*([\s\S]*?)```", code)
    if blocks:
        return blocks[-1].strip()
    return code.strip()


def run_python(code: str, excel_path: str, state: dict | None = None) -> str:
    code = _clean_code(code)
    stdout_capture = io.StringIO()
    # One namespace for globals and locals, so functions in the snippet can see its top-level names.
    injected = {
        "__builtins__": __builtins__,
        "openpyxl": openpyxl,
        "pd": pd,
        "pandas": pd,
        "json": _json,
        "re": _re,
        "Path": Path,
        "excel_path": excel_path,
    }
    if state is not None:
        injected["state"] = copy.deepcopy(state)  # a snippet must not modify the pipeline's state
    namespace = dict(injected)

    console.print("[bold yellow]▶ run_python[/bold yellow]")
    console.print(Syntax(code, "python", theme="monokai", line_numbers=False))

    old_stdout = sys.stdout
    sys.stdout = stdout_capture
    try:
        exec(code, namespace)  # noqa: S102
    except Exception:
        sys.stdout = old_stdout
        error = traceback.format_exc()
        console.print(f"[red]✗ error:[/red] {error}")
        return _json.dumps({"error": error})
    finally:
        sys.stdout = old_stdout

    output = stdout_capture.getvalue()
    new_vars = {
        k: v
        for k, v in namespace.items()
        if k not in injected and not k.startswith("_") and not callable(v) and not isinstance(v, ModuleType)
    }

    result: dict = {}
    if output:
        result["stdout"] = output
    if new_vars:
        result["locals"] = new_vars

    text = _json.dumps(result, default=str)
    console.print("[bold green]✓ result:[/bold green]", markup_escape(truncate(text, MAX_VALUE_CHARS)))
    return text


def dispatch(tool_name: str, tool_args: dict, excel_path: str, state: dict | None = None) -> str:
    """Run an exploration tool and return a size-limited result for the model."""
    if tool_name != "run_python":
        return _json.dumps({"error": f"Unknown tool: {tool_name}"})
    if not isinstance(tool_args.get("code"), str):
        return _json.dumps({"error": "Missing required argument: code"})
    result = _json.loads(run_python(tool_args["code"], excel_path, state=state))
    if "error" in result:
        return _json.dumps({"error": truncate(result["error"], MAX_STDOUT_CHARS)}, ensure_ascii=False)
    if "stdout" in result:
        return _json.dumps({"stdout": truncate(result["stdout"], MAX_STDOUT_CHARS)}, ensure_ascii=False)
    # Nothing printed: show the variables instead.
    return truncate(_json.dumps({"locals": abbreviate(result.get("locals", {}))}, ensure_ascii=False), MAX_STDOUT_CHARS)
