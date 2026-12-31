import json as _json
import re as _re

from rich.console import Console
from rich.markup import escape as markup_escape
from rich.syntax import Syntax

from pipeline import sandbox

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


def run_python(code: str, excel_path: str, state: dict | None = None, *, keep_outputs: bool = False) -> dict:
    """Run a script in the sandbox. Returns {"stdout", "locals"} or {"error"}.

    keep_outputs saves the Excel files the script creates next to the original (only for final answers).
    """
    code = _clean_code(code)
    console.print("[bold yellow]▶ run_python[/bold yellow]")
    console.print(Syntax(code, "python", theme="monokai", line_numbers=False))
    result = sandbox.execute(code, excel_path, state, keep_outputs=keep_outputs)
    if "error" in result:
        console.print("[red]✗ error:[/red]", markup_escape(result["error"]))
    else:
        text = _json.dumps(result, default=str)
        console.print("[bold green]✓ result:[/bold green]", markup_escape(truncate(text, MAX_VALUE_CHARS)))
    return result


def dispatch(tool_name: str, tool_args: dict, excel_path: str, state: dict | None = None) -> str:
    """Run an exploration tool and return a size-limited result for the model."""
    if tool_name != "run_python":
        return _json.dumps({"error": f"Unknown tool: {tool_name}"})
    if not isinstance(tool_args.get("code"), str):
        return _json.dumps({"error": "Missing required argument: code"})
    result = run_python(tool_args["code"], excel_path, state=state)
    if "error" in result:
        return _json.dumps({"error": truncate(result["error"], MAX_STDOUT_CHARS)}, ensure_ascii=False)
    if "stdout" in result:
        return _json.dumps({"stdout": truncate(result["stdout"], MAX_STDOUT_CHARS)}, ensure_ascii=False)
    # Nothing printed: show the variables instead.
    return truncate(_json.dumps({"locals": abbreviate(result.get("locals", {}))}, ensure_ascii=False), MAX_STDOUT_CHARS)
