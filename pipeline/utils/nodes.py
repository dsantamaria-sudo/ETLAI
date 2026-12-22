"""Node and routing functions for the step graph, plus the per-skill pipeline node."""
import json
from pathlib import Path
from typing import Any, Callable

from rich.console import Console
from rich.markup import escape as markup_escape
from rich.panel import Panel

from pipeline import cache as cache_module
from pipeline.config import MODEL, PROVIDER, client
from pipeline.execution import _extract_last_code, _load_checker, _parse_json_response, _run_cached_code
from pipeline.observability import llm_call_kwargs
from pipeline.skill import extract_section, load_skill
from pipeline.utils.state import PipelineState, StepState
from pipeline.utils.tools import TOOLS, dispatch

console = Console()


# ---------------------------------------------------------------------------
# Step graph nodes
# ---------------------------------------------------------------------------

def try_cache(s: StepState) -> dict:
    skill_dir = s["skill_path"]
    state = s["state"]
    solution_code = None if s.get("skip_cache") else cache_module.load_solution(skill_dir)

    if solution_code is None:
        console.print("[bold yellow][[CACHE EMPTY]][/bold yellow] No cached solution found.")
        return {"solution_code": None, "cache_hit": False}

    console.print("[bold cyan][[CACHE HIT]][/bold cyan] Running cached solution...")
    cached_output, error = _run_cached_code(solution_code, state["excel_path"], state=state)

    if error is not None:
        console.print(f"[bold red][[CACHE MISS]][/bold red] Cached code errored: {error}")
        return {
            "solution_code": solution_code,
            "cache_hit": False,
            "failure_code_error": error,
            "failure_reason": f"Code raised an error: {error}",
        }

    checker = _load_checker(skill_dir)
    if checker is not None:
        ok, reason = checker.check(cached_output, state)
        if not ok:
            console.print(f"[bold red][[CACHE MISS]][/bold red] Checker failed: {reason}")
            return {
                "solution_code": solution_code,
                "cache_hit": False,
                "failure_checker_error": reason,
                "failure_reason": reason,
            }
        console.print("[bold cyan][[CACHE HIT]][/bold cyan] Cached solution is valid. Returning.")
    else:
        console.print("[bold cyan][[CACHE HIT]][/bold cyan] No checker — using cached output.")

    cache_module.save_solution(skill_dir, solution_code)
    return {
        "solution_code": solution_code,
        "cache_hit": True,
        "output": cached_output,
        "ok": True,
        "check_reason": "",
        "last_code": None,
    }


def route_after_cache(s: StepState) -> str:
    return "hit" if s.get("cache_hit") else "miss"


def build_prompt(s: StepState) -> dict:
    override = s.get("instructions_override")
    instructions = override if override is not None else extract_section(s["skill_content"], "Instructions")
    system_prompt = (
        f"{instructions}\n\n"
        f"Always use the variable `excel_path` to reference the Excel file. Never hardcode file paths.\n\n"
        f"## Current state\n{json.dumps(s['state'], indent=2)}"
    )

    if s.get("solution_code") is not None and s.get("failure_reason") is not None:
        system_prompt += (
            f"\n\n## Previous solution (failed)\n"
            f"Reason: {s['failure_reason']}\n\n"
            f"{s['solution_code']}\n\n"
            f"Adjust this solution to handle the current case."
        )

    console.print(Panel(markup_escape(system_prompt), title="[bold blue]System Prompt[/bold blue]", border_style="blue"))

    return {
        "attempt": 1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "Please process the Excel file now."},
        ],
    }


def _assistant_message_dict(message: Any) -> dict:
    """Plain-dict copy of an assistant tool-call message, so the state stays checkpoint-serializable.

    model_dump keeps provider extras (e.g. MiniMax reasoning fields) that the next request may need.
    """
    if hasattr(message, "model_dump"):
        return message.model_dump(exclude_none=True)
    return {
        "role": "assistant",
        "content": message.content,
        "tool_calls": [
            {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
            for tc in message.tool_calls
        ],
    }


def llm_agent(s: StepState) -> dict:
    response = client.chat.completions.create(
        model=MODEL, messages=s["messages"], tools=TOOLS, **llm_call_kwargs("llm_agent")
    )
    choice = response.choices[0]
    if choice.finish_reason not in ("tool_calls", "stop"):
        raise RuntimeError(f"Unexpected finish_reason: {choice.finish_reason!r}")

    if choice.finish_reason == "tool_calls":
        new_msg = _assistant_message_dict(choice.message)
    else:
        new_msg = {"role": "assistant", "content": choice.message.content}
    return {"messages": s["messages"] + [new_msg], "finish_reason": choice.finish_reason}


def route_after_agent(s: StepState) -> str:
    return "tools" if s["finish_reason"] == "tool_calls" else "finalize"


def run_tools(s: StepState) -> dict:
    excel_path = s["state"]["excel_path"]
    assistant_msg = s["messages"][-1]
    new_messages = []
    for tool_call in assistant_msg["tool_calls"]:
        name = tool_call["function"]["name"]
        tool_args = json.loads(tool_call["function"]["arguments"])
        console.print(f"[bold yellow]⚙ tool call:[/bold yellow] {name}")
        result = dispatch(name, tool_args, excel_path)
        console.print(Panel(result, title="[bold green]Tool Result[/bold green]", border_style="green"))
        new_messages.append({"role": "tool", "tool_call_id": tool_call["id"], "content": result})
    return {"messages": s["messages"] + new_messages}


def finalize(s: StepState) -> dict:
    messages = s["messages"] + [
        {"role": "user", "content": "Now return your answer as a JSON object only, no extra text."}
    ]
    final = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        response_format={"type": "json_object"},
        **llm_call_kwargs("finalize_json"),
    )
    raw = final.choices[0].message.content
    messages = messages + [{"role": "assistant", "content": raw}]

    try:
        output = _parse_json_response(raw)
    except RuntimeError as exc:
        console.print(f"[bold red]✗ malformed JSON:[/bold red] {markup_escape(str(exc))}")
        return {"messages": messages, "output": None, "check_reason": str(exc)}

    console.print(Panel(json.dumps(output, indent=2), title="[bold magenta]Step Output[/bold magenta]", border_style="magenta"))
    return {"messages": messages, "output": output}


def check(s: StepState) -> dict:
    attempt, max_attempts = s["attempt"], s["max_attempts"]
    output = s.get("output")

    if output is None:
        ok, reason = False, s.get("check_reason") or "Model returned no output"
    else:
        checker = _load_checker(s["skill_path"])
        ok, reason = checker.check(output, s["state"]) if checker is not None else (True, "")

    if ok:
        console.print(f"[bold green]✓ verification passed[/bold green] [dim](attempt {attempt}/{max_attempts})[/dim]")
    else:
        console.print(
            f"[bold red]✗ verification failed[/bold red] [dim](attempt {attempt}/{max_attempts})[/dim]: "
            f"{markup_escape(reason)}"
        )
    return {"ok": ok, "check_reason": reason}


def route_after_check(s: StepState) -> str:
    if s["ok"] or s["attempt"] >= s["max_attempts"]:
        return "persist"
    return "retry"


def retry(s: StepState) -> dict:
    hint = (
        f"Your previous answer failed validation: {s['check_reason']}\n"
        "Investigate again with the tools if needed and fix the problem."
    )
    return {
        "attempt": s["attempt"] + 1,
        "messages": s["messages"] + [{"role": "user", "content": hint}],
    }


def persist(s: StepState) -> dict:
    last_code = _extract_last_code(s["messages"])
    if s.get("skip_cache"):
        return {"last_code": last_code}

    skill_dir = s["skill_path"]
    first_time = s.get("solution_code") is None

    if s["ok"] and first_time:
        if last_code:
            console.print("[bold cyan][[CACHE UPDATED]][/bold cyan] Saving first solution.")
            cache_module.save_solution(skill_dir, last_code)
    else:
        # Either a prior solution failed (never overwrite solution.py) or the model's answer
        # never passed the checker: log it for later retraining.
        console.print("[bold yellow][[FAILURE LOGGED]][/bold yellow] Logging failure and LLM suggestion.")
        cache_module.append_failure(
            skill_dir,
            code_error=s.get("failure_code_error"),
            checker_error=s.get("failure_checker_error") or (None if s["ok"] else s.get("check_reason")),
            excel_path=s["state"]["excel_path"],
            llm_suggestion=last_code,
            state=s["state"],
        )
    return {"last_code": last_code}


# ---------------------------------------------------------------------------
# Pipeline graph node
# ---------------------------------------------------------------------------

def make_skill_node(skill_path: str, index: int, total: int, max_attempts: int, invoke_step: Callable[..., StepState]):
    """Build the pipeline node that runs one skill through the step graph."""
    skill_name = Path(skill_path).name

    def node(ps: PipelineState) -> dict:
        skill_content = load_skill(skill_path)
        console.rule(
            f"[bold cyan]Step {index}/{total}: {skill_name}[/bold cyan] [dim]({PROVIDER} / {MODEL})[/dim]"
        )
        result = invoke_step(skill_content, dict(ps["data"]), skill_path, max_attempts=max_attempts)
        if not result.get("ok"):
            reason = result.get("check_reason") or "unknown reason"
            console.print(f"[bold red]Last verification failure:[/bold red] {markup_escape(reason)}")
            raise RuntimeError(f"Step '{skill_name}' failed after {max_attempts} attempt(s): {reason}")
        output = result.get("output") or {}
        console.print(f"[bold green]✓ {skill_name}[/bold green] — {json.dumps(output, default=str)}")
        return {"data": output}

    return node
