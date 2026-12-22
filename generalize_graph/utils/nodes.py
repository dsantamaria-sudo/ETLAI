"""Nodes of the generalize graph."""
import json
from pathlib import Path

from rich.console import Console
from rich.markup import escape as markup_escape
from rich.panel import Panel
from rich.table import Table

from generalize_graph.utils.state import GeneralizeState
from generalize_graph.utils.tools import build_synthesis_prompt, format_failures, test_cases
from pipeline.agent import invoke_step
from pipeline.config import MODEL, client
from pipeline.execution import _load_checker, strip_code_fences, validate_code
from pipeline.observability import llm_call_kwargs
from pipeline.skill import extract_section, load_skill

console = Console()


def collect(s: GeneralizeState) -> dict:
    """Phase 1: solve each test file individually with the pipeline's step graph (sequentially)."""
    skill_dir = s["skill_path"]
    cases = test_cases(skill_dir)
    if not cases:
        raise RuntimeError(f"No .xlsx files found in {Path(skill_dir) / 'optimization' / 'test_files'}")

    max_attempts = s.get("max_attempts", 10)
    skill_content = load_skill(skill_dir)
    console.rule("[bold cyan]Fase 1: Recopilando soluciones individuales[/bold cyan]")
    console.print(f"Ejecutando el LLM sobre {len(cases)} archivos (máx {max_attempts} intentos c/u)...\n")

    solutions = []
    for case in cases:
        name = Path(case["excel_path"]).name
        try:
            # The step graph retries internally, feeding the checker's reason back as a hint.
            result = invoke_step(skill_content, case["state"], skill_dir, skip_cache=True, max_attempts=max_attempts)
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the collection
            console.print(f"  [red]✗ {name}:[/red] {markup_escape(str(exc))}")
            continue

        if not result.get("ok"):
            console.print(f"  [red]✗ {name}: sin solución válida tras {max_attempts} intentos[/red]")
        elif not result.get("last_code"):
            console.print(f"  [yellow]✗ {name}: respuesta válida pero el modelo no generó código[/yellow]")
        else:
            solutions.append({"file": case["excel_path"], "code": result["last_code"], "output": result["output"]})
            console.print(f"  [green]✓[/green] {name}")

    console.print(f"\n[bold]Recopiladas {len(solutions)}/{len(cases)} soluciones verificadas.[/bold]")
    update = {"solutions": solutions, "total_files": len(cases), "iteration": 0, "failure_info": None}
    if not solutions:
        console.print("[bold red]Sin soluciones recopiladas. Abortando.[/bold red]")
        update["status"] = "no_solutions"
    return update


def route_after_collect(s: GeneralizeState) -> str:
    return "end" if s.get("status") == "no_solutions" else "synthesize"


def synthesize(s: GeneralizeState) -> dict:
    iteration = s.get("iteration", 0) + 1
    console.rule(f"[bold cyan]Fase 2 — Iteración {iteration}/{s.get('max_iterations', 5)}[/bold cyan]")
    console.print("[bold]Sintetizando solución generalizada...[/bold]")
    instructions = extract_section(load_skill(s["skill_path"]), "Instructions")
    prompt = build_synthesis_prompt(instructions, s["solutions"], s.get("failure_info"))
    response = client.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": prompt}], **llm_call_kwargs("synthesize")
    )
    code = strip_code_fences(response.choices[0].message.content)
    console.print(Panel(markup_escape(code), title="[bold blue]Propuesta solution.py[/bold blue]", border_style="blue"))
    return {"iteration": iteration, "code": code}


def validate(s: GeneralizeState) -> dict:
    console.print("[bold]Validando contra los test files...[/bold]")
    passed, total, failures = validate_code(s["code"], test_cases(s["skill_path"]), _load_checker(s["skill_path"]))
    pct = passed / total * 100 if total else 0
    style = "green" if passed == total else "red"
    console.print(f"[bold]Score:[/bold] [{style}]{passed}/{total} passed ({pct:.0f}%)[/{style}]")
    if failures:
        table = Table(title="Failures", header_style="bold red", show_lines=True)
        table.add_column("File", style="red", no_wrap=True)
        table.add_column("Output")
        table.add_column("Reason")
        for fc in failures:
            table.add_row(fc["filename"], json.dumps(fc["output"], default=str), fc["reason"])
        console.print(table)

    update = {"passed": passed, "total": total, "failures": failures, "failure_info": format_failures(failures) or None}
    if passed < total and s["iteration"] >= s.get("max_iterations", 5):
        console.print(
            f"[bold red]No se alcanzó 100% tras {s['iteration']} iteraciones.[/bold red]\n"
            "Considera revisar los test files o aumentar --max-iterations."
        )
        update["status"] = "max_iterations"
    return update


def route_after_validate(s: GeneralizeState) -> str:
    if s["passed"] == s["total"]:
        return "save"
    return "end" if s.get("status") == "max_iterations" else "synthesize"


def save(s: GeneralizeState) -> dict:
    solution_path = Path(s["skill_path"]) / "solution.py"
    solution_path.write_text(s["code"], encoding="utf-8")
    console.print(
        Panel(
            f"[green]✓[/green] Guardado en [bold]{solution_path}[/bold]\n"
            f"[green]✓[/green] El pipeline ejecutará este código sin llamar al LLM.",
            title="[bold green]¡Generalización completada![/bold green]",
            border_style="green",
        )
    )
    return {"status": "saved"}
