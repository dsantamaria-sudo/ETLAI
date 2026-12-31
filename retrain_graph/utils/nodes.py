"""Nodes of the retrain graph."""
import difflib
from pathlib import Path

from langgraph.types import interrupt
from rich.console import Console
from rich.markup import escape as markup_escape
from rich.panel import Panel
from rich.syntax import Syntax

from pipeline.cache import load_failures, load_solution
from pipeline.config import LLM_OPTIONS, MODEL, client
from pipeline.execution import _load_checker, strip_code_fences, validate_code
from pipeline.observability import llm_call_kwargs
from pipeline.skill import extract_section, load_skill
from retrain_graph.utils.state import RetrainState
from retrain_graph.utils.tools import (
    build_retrain_prompt,
    build_validation_cases,
    format_validation_failures,
)

console = Console()


def load(s: RetrainState) -> dict:
    skill_dir = s["skill_path"]
    solution = load_solution(skill_dir)
    if solution is None:
        raise RuntimeError(f"No solution.py found in {skill_dir}. Run the pipeline first to generate one.")

    failure_records = load_failures(skill_dir)
    if not failure_records:
        console.print("[yellow]No failures recorded in failures.jsonl. Nothing to retrain on.[/yellow]")
        return {"solution": solution, "failure_records": [], "status": "no_failures"}

    cases = build_validation_cases(skill_dir, failure_records)
    console.print(
        f"[bold]Retraining[/bold] {Path(skill_dir).name} — {len(failure_records)} failure(s), "
        f"{len(cases)} validation case(s)"
    )
    passed, total, failures = validate_code(solution, cases, _load_checker(skill_dir))
    console.print(f"Current solution.py: {passed}/{total} passed")
    baseline = f"It passes {passed} of {total}."
    if failures:
        baseline += f" It fails:\n{format_validation_failures(failures)}"
    return {
        "solution": solution, "failure_records": failure_records, "cases": cases, "baseline": baseline, "iteration": 0
    }


def route_after_load(s: RetrainState) -> str:
    return "end" if s.get("status") == "no_failures" else "propose"


def propose(s: RetrainState) -> dict:
    iteration = s.get("iteration", 0) + 1
    console.rule(f"[bold cyan]Retrain {iteration}/{s.get('max_iterations', 5)}[/bold cyan]")
    instructions = extract_section(load_skill(s["skill_path"]), "Instructions")
    prompt = build_retrain_prompt(
        instructions, s["solution"], s["baseline"], s["failure_records"], s.get("code"), s.get("validation_feedback")
    )
    response = client.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": prompt}], **LLM_OPTIONS, **llm_call_kwargs("retrain")
    )
    code = strip_code_fences(response.choices[0].message.content)
    console.print(Panel(Syntax(code, "python", theme="monokai"), title="[green]Proposed solution.py[/green]"))
    return {"iteration": iteration, "code": code}


def validate(s: RetrainState) -> dict:
    checker = _load_checker(s["skill_path"])
    passed, total, failures = validate_code(s["code"], s["cases"], checker)
    if total == 0:
        console.print("[yellow]No validation cases on disk (no test_files and failing files missing).[/yellow]")
    else:
        style = "green" if passed == total else "red"
        console.print(f"[bold]Validation:[/bold] [{style}]{passed}/{total} passed[/{style}]")
        for f in failures:
            console.print(f"  [red]✗ {f['filename']}[/red]: {markup_escape(str(f['reason']))}")

    update = {"passed": passed, "total": total, "failures": failures}
    if passed < total:
        update["validation_feedback"] = format_validation_failures(failures)
        if s["iteration"] >= s.get("max_iterations", 5):
            console.print("[bold red]Validation still failing after the last iteration. solution.py unchanged.[/bold red]")
            update["status"] = "validation_failed"
    return update


def route_after_validate(s: RetrainState) -> str:
    if s["passed"] == s["total"]:
        return "review"
    return "end" if s.get("status") == "validation_failed" else "propose"


def review(s: RetrainState) -> dict:
    """Human approval. Kept free of side effects: on resume LangGraph re-runs this node from the start."""
    if s.get("auto_approve"):
        return {"approved": True}
    diff = "".join(
        difflib.unified_diff(
            s["solution"].splitlines(keepends=True),
            s["code"].splitlines(keepends=True),
            fromfile="solution.py (current)",
            tofile="solution.py (proposed)",
        )
    )
    decision = interrupt(
        {
            "kind": "approve_solution",
            "skill": Path(s["skill_path"]).name,
            "validation": f"{s['passed']}/{s['total']} passed",
            "diff": diff,
            "question": "Apply this solution.py?",
        }
    )
    approved = decision.get("approved", False) if isinstance(decision, dict) else bool(decision)
    return {"approved": approved, **({} if approved else {"status": "rejected"})}


def route_after_review(s: RetrainState) -> str:
    return "save" if s.get("approved") else "end"


def save(s: RetrainState) -> dict:
    skill_dir = Path(s["skill_path"])
    (skill_dir / "solution.py").write_text(s["code"], encoding="utf-8")
    console.print(f"[bold green]✓ solution.py updated for {skill_dir.name}[/bold green]")
    if s.get("clear_after"):
        (skill_dir / "failures.jsonl").unlink(missing_ok=True)
        console.print("[dim]failures.jsonl cleared[/dim]")
    return {"status": "saved"}
