"""CLI: compare the learned solution.py with the LLM agent on every skill's labelled test files."""
import argparse
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.markup import escape
from rich.table import Table

load_dotenv()

from pipeline.agent import DEFAULT_SKILL_PATHS  # noqa: E402
from pipeline.config import LLM_OPTIONS, MODEL  # noqa: E402
from pipeline.evaluation import SOLVERS, evaluate_solver, labelled_files  # noqa: E402
from pipeline.observability import session  # noqa: E402
from pipeline.utils import nodes, tools  # noqa: E402

console = Console()
COLUMNS = ["Skill", "Solver", "Correct", "LLM calls", "Tokens in", "Tokens out", "Cost (USD)", "s / file"]


def to_row(r: dict, price_in: float | None, price_out: float | None) -> list[str]:
    if not r["calls"]:
        cost = "0"
    elif price_in is None or price_out is None:
        cost = "-"
    else:
        cost = f"{(r['input'] * price_in + r['output'] * price_out) / 1_000_000:.4f}"
    return [
        r["skill"], r["solver"], f"{r['correct']}/{r['files']}", str(r["calls"]), f"{r['input']:,}", f"{r['output']:,}",
        cost, f"{r['seconds'] / r['files']:.2f}",
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skills", nargs="*", default=DEFAULT_SKILL_PATHS, help="Skill folders (default: all)")
    parser.add_argument("--solver", choices=[*SOLVERS, "both"], default="code", help="'llm' and 'both' call the model")
    parser.add_argument("--files", nargs="+", metavar="NAME", help="Only these test files, e.g. file_1 file_10")
    parser.add_argument("--price-in", type=float, metavar="USD", help="Price per million input tokens")
    parser.add_argument("--price-out", type=float, metavar="USD", help="Price per million output tokens")
    parser.add_argument("--out", metavar="FILE.md", help="Also write the table as Markdown")
    args = parser.parse_args()

    nodes.console.quiet = tools.console.quiet = True  # only the summary matters here
    solvers = SOLVERS if args.solver == "both" else (args.solver,)
    effort = LLM_OPTIONS.get("reasoning_effort")
    model = MODEL + (f" (reasoning {effort})" if effort else "")
    started = datetime.now()

    results = []
    with session(f"evaluation-{started:%Y%m%d-%H%M%S}"):
        for skill_path in args.skills:
            files = [f for f in labelled_files(skill_path) if not args.files or f.stem in args.files]
            if not files:
                console.print(f"[dim]{Path(skill_path).name}: no labelled test files, skipped[/dim]")
                continue
            for solver in solvers:
                with console.status(f"{Path(skill_path).name} / {solver}: {len(files)} file(s)"):
                    results.append(evaluate_solver(skill_path, solver, files))

    title = f"Evaluation {started:%Y-%m-%d}" + (f" - {model}" if "llm" in solvers else "")
    table = Table(*COLUMNS, title=title)
    rows = [to_row(r, args.price_in, args.price_out) for r in results]
    for row in rows:
        table.add_row(*row)
    console.print(table)
    for r in results:
        for f in r["failures"]:
            console.print(f"[red]x[/red] {r['skill']} / {r['solver']} / {f['file']}: {escape(f['reason'][:300])}")

    if args.out:
        lines = [f"### {title}", "", "| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
        lines += ["| " + " | ".join(row) + " |" for row in rows]
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
        console.print(f"Saved to {args.out}")


if __name__ == "__main__":
    main()
