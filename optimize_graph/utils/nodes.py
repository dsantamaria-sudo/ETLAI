"""Nodes of the optimize graph."""
import json
from pathlib import Path

from langgraph.types import interrupt
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from optimize_graph.utils.state import OptimizeState
from optimize_graph.utils.tools import (
    append_result,
    evaluate_skill,
    instructions_diff,
    propose_instructions,
    save_history,
    write_instructions,
)
from pipeline.skill import extract_section, load_skill

console = Console()


def evaluate(s: OptimizeState) -> dict:
    skill_dir = s["skill_path"]
    iteration = s.get("iteration", 0) + 1
    console.rule(f"[bold cyan]Iteration {iteration}/{s.get('max_iterations', 10)} — {Path(skill_dir).name}[/bold cyan]")

    # Reload from disk each iteration so we always use the latest SKILL.md
    current_instructions = extract_section(load_skill(skill_dir), "Instructions")
    result = evaluate_skill(skill_dir)

    target = s.get("target_score", 1.0)
    style = "green" if result["score"] >= target else "red"
    console.print(
        f"[bold]Score:[/bold] [{style}]{result['passed']}/{result['total']} passed ({result['score'] * 100:.0f}%)[/{style}]"
    )
    if result["failures"]:
        table = Table(title="Failures", show_header=True, header_style="bold red")
        table.add_column("File", style="red", no_wrap=True)
        table.add_column("Output")
        table.add_column("Reason")
        for fc in result["failures"]:
            table.add_row(fc["filename"], json.dumps(fc["output"], default=str), fc["reason"])
        console.print(table)

    update = {"iteration": iteration, "current_instructions": current_instructions, **result}
    if result["score"] >= target:
        console.print("[bold green]Ya está optimizado. Saliendo.[/bold green]")
        update["status"] = "optimized"
    return update


def route_after_evaluate(s: OptimizeState) -> str:
    return "end" if s.get("status") == "optimized" else "propose"


def propose(s: OptimizeState) -> dict:
    console.print("[bold]Calling optimizer…[/bold]")
    proposed = propose_instructions(s["current_instructions"], s["failures"])
    diff = instructions_diff(s["current_instructions"], proposed)
    update = {"proposed_instructions": proposed, "diff": diff}
    if not diff:
        console.print("[yellow]No changes proposed.[/yellow]")
        update["status"] = "no_changes"
    return update


def route_after_propose(s: OptimizeState) -> str:
    return "end" if s.get("status") == "no_changes" else "review"


def review(s: OptimizeState) -> dict:
    """Human approval. Kept free of side effects: on resume LangGraph re-runs this node from the start."""
    decision = interrupt(
        {
            "kind": "approve_instructions",
            "skill": Path(s["skill_path"]).name,
            "iteration": s["iteration"],
            "score": f"{s['passed']}/{s['total']}",
            "diff": s["diff"],
            "question": "¿Aplicar esta versión?",
        }
    )
    approved = decision.get("approved", False) if isinstance(decision, dict) else bool(decision)
    if not approved:
        console.print("[yellow]Terminando sin aplicar cambios.[/yellow]")
    return {"approved": approved, **({} if approved else {"status": "rejected"})}


def route_after_review(s: OptimizeState) -> str:
    return "apply" if s.get("approved") else "end"


def apply(s: OptimizeState) -> dict:
    skill_dir = s["skill_path"]
    version = save_history(skill_dir, s["current_instructions"])
    write_instructions(skill_dir, load_skill(skill_dir), s["proposed_instructions"])
    append_result(skill_dir, version=version, score=s["score"], passed=s["passed"], total=s["total"])
    console.print(
        Panel(
            f"[green]✓[/green] v{version} guardada en [dim]optimization/history/[/dim]\n"
            f"[green]✓[/green] SKILL.md actualizado\n"
            f"[green]✓[/green] Entrada añadida a [dim]optimization/results.jsonl[/dim]",
            title=f"[bold green]Versión v{version} aplicada[/bold green]",
            border_style="green",
        )
    )
    update = {"version": version, "approved": False}
    if s["iteration"] >= s.get("max_iterations", 10):
        update["status"] = "max_iterations"
    return update


def route_after_apply(s: OptimizeState) -> str:
    return "end" if s.get("status") == "max_iterations" else "evaluate"
