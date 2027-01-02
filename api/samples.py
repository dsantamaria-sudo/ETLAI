"""Invented spreadsheets to try the demo in one click. The files are in api/static/samples/, so visitors can open them."""
from pathlib import Path

FOLDER = Path(__file__).parent / "static" / "samples"

SAMPLES = [
    {"file": "quarterly_sales.xlsx", "label": "Sales report", "about": "titles, subtotals and an empty column"},
    {"file": "customer_list.xlsx", "label": "Customer list", "about": "loose notes and an incomplete record"},
    {
        "file": "marketing_budget.xlsx",
        "label": "Marketing budget",
        "about": "fools the learned code, so you can watch the agent fix it",
        "hint": "Two quarterly summaries, Q1 and Q2, are still mixed with the data.",
        "fix": {"skill": "strip_totals", "text": "The Q1 and Q2 rows are quarterly summaries, not data. Remove them."},
    },
]


def read(name: str) -> bytes | None:
    return (FOLDER / name).read_bytes() if any(s["file"] == name for s in SAMPLES) else None
