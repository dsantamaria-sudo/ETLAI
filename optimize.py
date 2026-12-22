"""CLI for the optimize graph (optimize_graph/agent.py)."""
import argparse
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm
from rich.text import Text

load_dotenv()

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from optimize_graph.agent import build_graph  # noqa: E402
from pipeline.runner import run_graph_interactive  # noqa: E402

console = Console()


def render_diff(diff: str) -> None:
    text = Text()
    for line in diff.splitlines(keepends=True):
        if line.startswith("+") and not line.startswith("+++"):
            text.append(line, style="bold green")
        elif line.startswith("-") and not line.startswith("---"):
            text.append(line, style="bold red")
        elif line.startswith("@@"):
            text.append(line, style="cyan")
        else:
            text.append(line, style="dim")
    console.print(Panel(text, title="[bold yellow]Diff: Instructions[/bold yellow]", border_style="yellow"))


def ask_approval(payload: dict) -> bool:
    render_diff(payload["diff"])
    return Confirm.ask(payload.get("question", "¿Aplicar esta versión?"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Optimize a skill's ## Instructions section")
    parser.add_argument("skill_path", help="Path to the skill directory (e.g. skills/detect_headers)")
    parser.add_argument("--max-iterations", type=int, default=10, metavar="N")
    parser.add_argument("--target-score", type=float, default=1.0, metavar="F")
    args = parser.parse_args()

    skill_dir = Path(args.skill_path)
    if not skill_dir.is_dir():
        console.print(f"[bold red]Error:[/bold red] {skill_dir} is not a directory.")
        raise SystemExit(1)

    graph = build_graph().compile(checkpointer=InMemorySaver())
    try:
        result = run_graph_interactive(
            graph,
            {"skill_path": str(skill_dir), "max_iterations": args.max_iterations, "target_score": args.target_score},
            ask_approval,
            trace_name="optimize",
            metadata={"skill": skill_dir.name},
        )
    except RuntimeError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise SystemExit(1)
    console.print(f"[dim]Estado final: {result.get('status')}[/dim]")


if __name__ == "__main__":
    main()
