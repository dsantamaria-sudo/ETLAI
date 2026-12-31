"""CLI for the retrain graph (retrain_graph/agent.py): fix solution.py from accumulated real-world failures."""
import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from rich.console import Console  # noqa: E402
from rich.panel import Panel  # noqa: E402
from rich.prompt import Confirm  # noqa: E402
from rich.syntax import Syntax  # noqa: E402

from pipeline.runner import run_graph_interactive  # noqa: E402
from retrain_graph.agent import build_graph  # noqa: E402

console = Console()


def ask_approval(payload: dict) -> bool:
    console.print(Panel(Syntax(payload["diff"] or "(no changes)", "diff"), title="[yellow]Diff: solution.py[/yellow]"))
    console.print(f"Validation: [bold]{payload['validation']}[/bold]")
    return Confirm.ask(payload.get("question", "Apply this solution.py?"))


def retrain(skill_path: str, clear_after: bool = False, auto_approve: bool = False, max_iterations: int = 5) -> dict:
    graph = build_graph().compile(checkpointer=InMemorySaver())
    return run_graph_interactive(
        graph,
        {
            "skill_path": skill_path,
            "clear_after": clear_after,
            "auto_approve": auto_approve,
            "max_iterations": max_iterations,
        },
        ask_approval,
        trace_name="retrain",
        metadata={"skill": Path(skill_path).name},
    )


def main():
    parser = argparse.ArgumentParser(description="Retrain solution.py using accumulated real-world failures.")
    parser.add_argument("skill_path", help="Path to the skill directory, e.g. skills/detect_headers")
    parser.add_argument("--clear", action="store_true", help="Delete failures.jsonl after saving")
    parser.add_argument("--yes", action="store_true", help="Save without asking when validation passes")
    parser.add_argument("--max-iterations", type=int, default=5, metavar="N",
                        help="Max rewrite + validation cycles (default: 5)")
    args = parser.parse_args()

    try:
        result = retrain(args.skill_path, clear_after=args.clear, auto_approve=args.yes, max_iterations=args.max_iterations)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(1)
    console.print(f"[dim]Final status: {result.get('status')}[/dim]")
    if result.get("status") in ("validation_failed", "rejected"):
        sys.exit(1)


if __name__ == "__main__":
    main()
