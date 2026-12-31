"""Node and routing functions for the step graph, plus the per-skill pipeline node."""
import json
from pathlib import Path
from typing import Callable

import pandas as pd
from langgraph.types import interrupt
from rich.console import Console
from rich.markup import escape as markup_escape
from rich.panel import Panel

from pipeline import cache as cache_module
from pipeline.config import MODEL, PROVIDER
from pipeline.execution import _load_checker, _run_cached_code, run_submission
from pipeline.llm import complete
from pipeline.observability import score
from pipeline.skill import extract_section, load_skill
from pipeline.utils.state import PipelineState, StepState
from pipeline.utils.tools import MAX_STDOUT_CHARS, SUBMIT_TOOL, TOOLS, abbreviate, dispatch, truncate

console = Console()


# ---------------------------------------------------------------------------
# Step graph nodes
# ---------------------------------------------------------------------------

def try_cache(s: StepState) -> dict:
    skill_dir = s["skill_path"]
    state = s["state"]
    solution_code = s.get("session_code")
    if solution_code is None and not s.get("skip_cache"):
        solution_code = cache_module.load_solution(skill_dir)

    if s.get("feedback"):
        console.print("[bold yellow][[CORRECTION]][/bold yellow] The user asked for changes: calling the agent.")
        return {"solution_code": solution_code, "cache_hit": False, "failure_reason": "The user rejected its result."}

    if solution_code is None:
        console.print("[bold yellow][[CACHE EMPTY]][/bold yellow] No cached solution found.")
        return {"solution_code": None, "cache_hit": False}

    console.print("[bold cyan][[CACHE HIT]][/bold cyan] Running cached solution...")
    cached_output, error = _run_cached_code(solution_code, state["excel_path"], state=state)

    if error is not None:
        console.print(f"[bold red][[CACHE MISS]][/bold red] Cached code errored: {markup_escape(error)}")
        score("checker_passed", False, comment=error[-500:])
        return {
            "solution_code": solution_code,
            "cache_hit": False,
            "failure_code_error": error,
            "failure_reason": f"Code raised an error: {error}",
        }

    checker = _load_checker(skill_dir)
    if checker is not None:
        ok, reason = checker.check(cached_output, state)
        score("checker_passed", ok, comment=reason)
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

    if s.get("session_code") is None:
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
        "## How to answer\n"
        "Explore the file with `run_python`, then deliver the answer by calling `submit_solution` with a Python script. "
        "Never write the result yourself: where the instructions say to return a JSON object, the script must print it, "
        "complete, with `print(json.dumps(result, default=str))`.\n"
        "- `excel_path` and `state` are already defined in both tools. Read values from `state`; never hardcode file "
        "paths, row numbers or data, because the script will be reused on other files.\n"
        "- The script starts from scratch: it cannot use variables or files created while exploring.\n"
        "- Row and column indices are 0-based, as in `pd.read_excel(excel_path, header=None)`.\n\n"
        "## Current state\n"
        "Long values are abbreviated here; the `state` variable has them complete.\n"
        f"{json.dumps(abbreviate(s['state']), indent=2, default=str)}"
    )

    if s.get("solution_code") is not None and s.get("failure_reason") is not None:
        system_prompt += (
            f"\n\n## Previous solution (failed)\n"
            f"Reason: {s['failure_reason']}\n\n"
            f"{s['solution_code']}\n\n"
            f"Adjust this solution to handle the current case."
        )

    if s.get("feedback"):
        corrections = "\n".join(f"- {text}" for text in s["feedback"])
        system_prompt += (
            "\n\n## Corrections from the user\n"
            "The user reviewed the result of this step and says (all of them must hold):\n"
            f"{corrections}\n\n"
            "The user sees the file in Excel: rows are numbered from 1 and columns have letters, so Excel row N is "
            "index N-1 here and column A is index 0. Check in the file what they mean. Prefer a rule that explains the "
            "correction; if there is none, this time you may refer to specific rows or columns."
        )

    console.print(Panel(markup_escape(system_prompt), title="[bold blue]System Prompt[/bold blue]", border_style="blue"))

    return {
        "attempt": 1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "Please process the Excel file now."},
        ],
    }


def llm_agent(s: StepState) -> dict:
    message = complete(s["messages"], "llm_agent", tools=TOOLS)
    return {
        "messages": s["messages"] + [message],
        "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
    }


def route_after_agent(s: StepState) -> str:
    return "tools" if s["finish_reason"] == "tool_calls" else "execute"


def run_tools(s: StepState) -> dict:
    new_messages, submitted = [], None
    for tool_call in s["messages"][-1]["tool_calls"]:
        name = tool_call["function"]["name"]
        console.print(f"[bold yellow]⚙ tool call:[/bold yellow] {name}")
        try:
            tool_args = json.loads(tool_call["function"]["arguments"])
        except json.JSONDecodeError as exc:
            result = json.dumps({"error": f"Invalid JSON arguments: {exc}"})
        else:
            if name == SUBMIT_TOOL and isinstance(tool_args.get("code"), str):
                submitted = tool_args["code"]
                result = "Script received. It will now be executed and validated."
            elif name == SUBMIT_TOOL:
                result = json.dumps({"error": "Missing required argument: code"})
            else:
                result = dispatch(name, tool_args, s["state"]["excel_path"], state=s["state"])
        console.print(Panel(markup_escape(result), title="[bold green]Tool Result[/bold green]", border_style="green"))
        new_messages.append({"role": "tool", "tool_call_id": tool_call["id"], "content": result})
    return {"messages": s["messages"] + new_messages, "submitted_code": submitted}


def route_after_tools(s: StepState) -> str:
    return "execute" if s.get("submitted_code") else "llm_agent"


def execute(s: StepState) -> dict:
    """Run the submitted script. Its output goes straight to the pipeline state; the model never retypes it."""
    code = s.get("submitted_code")
    if not code:
        return {"output": None, "check_reason": f"No script was submitted. Deliver the answer by calling `{SUBMIT_TOOL}`."}

    output, error = run_submission(code, s["state"]["excel_path"], s["state"])
    if error is not None:
        return {"output": None, "check_reason": truncate(error, MAX_STDOUT_CHARS)}
    console.print(
        Panel(
            markup_escape(json.dumps(abbreviate(output), indent=2, default=str)),
            title="[bold magenta]Step Output[/bold magenta]",
            border_style="magenta",
        )
    )
    return {"output": output}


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
    score("checker_passed", ok, comment=reason)
    return {"ok": ok, "check_reason": reason}


def route_after_check(s: StepState) -> str:
    if s["ok"] or s["attempt"] >= s["max_attempts"]:
        return "persist"
    return "retry"


def retry(s: StepState) -> dict:
    hint = (
        f"Your script failed validation: {s['check_reason']}\n"
        "Investigate again with the tools if needed, fix the script and submit it again."
    )
    return {
        "attempt": s["attempt"] + 1,
        "submitted_code": None,
        "messages": s["messages"] + [{"role": "user", "content": hint}],
    }


def persist(s: StepState) -> dict:
    last_code = s.get("submitted_code")
    # Corrections are only recorded once the user accepts the final result (see save_corrections).
    if s.get("skip_cache") or s.get("feedback") or s.get("session_code"):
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

# Steps the user can correct in a review. The later ones only copy what these found.
REVIEWABLE_SKILLS = ("detect_headers", "detect_bottom", "strip_totals", "strip_empty_cols")
PREVIEW_ROWS = 5
MAX_REMOVED_SHOWN = 10


def step_input(ps: PipelineState, previous: list[str]) -> dict:
    """The state a skill receives: the initial data plus the outputs of the skills before it.

    Not simply ps["data"], because when a step is repeated after a correction that already has later results.
    """
    outputs = ps.get("outputs") or {}
    produced = {key for output in outputs.values() for key in output}
    state = {k: v for k, v in ps["data"].items() if k not in produced}
    for name in previous:
        state.update(outputs.get(name, {}))
    return state


def make_skill_node(
    skill_path: str, index: int, total: int, max_attempts: int, invoke_step: Callable[..., StepState], previous: list[str]
):
    """Build the pipeline node that runs one skill through the step graph."""
    skill_name = Path(skill_path).name

    def node(ps: PipelineState) -> dict:
        skill_content = load_skill(skill_path)
        console.rule(
            f"[bold cyan]Step {index}/{total}: {skill_name}[/bold cyan] [dim]({PROVIDER} / {MODEL})[/dim]"
        )
        pending = ps.get("pending")
        correcting = bool(pending) and pending["skill"] == skill_name
        feedback = [*(ps.get("feedback") or {}).get(skill_name, []), pending["text"]] if correcting else None
        result = invoke_step(
            skill_content,
            step_input(ps, previous),
            skill_path,
            max_attempts=max_attempts,
            session_code=(ps.get("code") or {}).get(skill_name),
            feedback=feedback,
        )
        used_llm = not result.get("cache_hit")
        attempts = result.get("attempt", 0)
        score("used_llm", used_llm)
        score("llm_attempts", attempts)
        step = {"skill": skill_name, "used_llm": used_llm, "attempts": attempts}
        if not result.get("ok"):
            reason = result.get("check_reason") or "unknown reason"
            console.print(f"[bold red]Last verification failure:[/bold red] {markup_escape(reason)}")
            if correcting:
                # Keep the previous result and tell the user, instead of losing the whole run.
                output = ps["outputs"][skill_name]
                return {"data": output, "steps": [step], "pending": None, "notice": reason}
            raise RuntimeError(f"Step '{skill_name}' failed after {max_attempts} attempt(s): {reason}")

        output = result.get("output") or {}
        console.print(f"[bold green]✓ {skill_name}[/bold green] — {markup_escape(json.dumps(abbreviate(output), default=str))}")
        update = {"data": output, "steps": [step], "outputs": {skill_name: output}}
        if used_llm and result.get("last_code"):
            update["code"] = {skill_name: result["last_code"]}
        if correcting:
            update.update(feedback={skill_name: feedback}, pending=None, notice=None)
        return update

    return node


def review(ps: PipelineState) -> dict:
    """Show what was found and wait for the user. No side effects: LangGraph re-runs this node on resume.

    Resume with {"action": "export"} or {"action": "fix", "skill": <reviewable skill>, "text": <what is wrong>}.
    """
    data = ps["data"]
    df = pd.read_excel(data["excel_path"], header=None)
    removed = []
    for i in data["excluded_rows"][:MAX_REMOVED_SHOWN]:
        cells = df.iloc[i].dropna().tolist() if i < len(df) else []
        removed.append({"row": i, "cells": [truncate(str(v), 40) for v in cells[:6]]})
    decision = interrupt(
        {
            "header_row": data["header_row"],
            "data_end_row": data["data_end_row"],
            "headers": data["headers"],
            "row_count": len(data["rows"]),
            "preview": data["rows"][:PREVIEW_ROWS],
            "removed": removed,
            "removed_count": len(data["excluded_rows"]),
            "corrected": list(ps.get("feedback") or {}),
            "notice": ps.get("notice"),
        }
    )
    if decision.get("action") != "fix":
        return {"pending": None}
    if decision.get("skill") not in REVIEWABLE_SKILLS or not str(decision.get("text") or "").strip():
        raise ValueError(f"Invalid correction: {decision!r}")
    return {"pending": {"skill": decision["skill"], "text": decision["text"].strip()}, "notice": None}


def make_save_corrections(skill_paths: list[str]):
    """Build the node that records accepted corrections, so retrain can learn from them later."""
    names = [Path(p).name for p in skill_paths]

    def save_corrections(ps: PipelineState) -> dict:
        for skill_name, texts in (ps.get("feedback") or {}).items():
            position = names.index(skill_name)
            cache_module.save_correction(
                skill_paths[position],
                state=step_input(ps, names[:position]),
                output=ps["outputs"][skill_name],
                texts=texts,
                code=(ps.get("code") or {}).get(skill_name),
            )
            console.print(f"[bold cyan][[CORRECTION SAVED]][/bold cyan] {skill_name}: run retrain.py to learn from it.")
        return {}

    return save_corrections
