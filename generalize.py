"""CLI for the generalize graph (generalize_graph/agent.py)."""
import argparse
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console

load_dotenv()

from generalize_graph.agent import graph  # noqa: E402
from pipeline.runner import run_graph_interactive  # noqa: E402

console = Console()


def main() -> None:
    parser = argparse.ArgumentParser(description="Synthesize a generalized solution.py from per-file LLM solutions")
    parser.add_argument("skill_path", help="Path to the skill directory (e.g. skills/detect_headers)")
    parser.add_argument("--max-iterations", type=int, default=5, metavar="N",
                        help="Max synthesis+validation cycles (default: 5)")
    parser.add_argument("--max-attempts", type=int, default=10, metavar="N",
                        help="Max LLM attempts per file in collection phase (default: 10)")
    args = parser.parse_args()

    skill_dir = Path(args.skill_path)
    if not skill_dir.is_dir():
        console.print(f"[bold red]Error:[/bold red] {skill_dir} is not a directory.")
        raise SystemExit(1)

    try:
        result = run_graph_interactive(
            graph,
            {"skill_path": str(skill_dir), "max_iterations": args.max_iterations, "max_attempts": args.max_attempts},
            on_interrupt=None,  # this graph never pauses
            trace_name="generalize",
            metadata={"skill": skill_dir.name},
        )
    except RuntimeError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise SystemExit(1)
    if result.get("status") != "saved":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
