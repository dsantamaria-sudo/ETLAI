"""State of the retrain graph."""
from typing import TypedDict


class RetrainState(TypedDict, total=False):
    # inputs
    skill_path: str
    max_iterations: int          # rewrite + validate cycles (default 5)
    auto_approve: bool           # skip the human review interrupt
    clear_after: bool            # delete failures.jsonl after saving
    # loaded
    solution: str
    baseline: str                # how the current solution.py does on the validation cases
    failure_records: list[dict]
    cases: list[dict]            # validation cases: {"excel_path", "state"}
    # loop
    iteration: int
    code: str
    passed: int
    total: int
    failures: list[dict]         # validation failures: {"filename", "output", "reason"}
    validation_feedback: str | None
    approved: bool
    status: str                  # no_failures | validation_failed | rejected | saved
