"""State of the generalize graph."""
from typing import TypedDict


class GeneralizeState(TypedDict, total=False):
    # inputs
    skill_path: str
    max_iterations: int        # synthesis + validation cycles (default 5)
    max_attempts: int          # step-graph attempts per test file while collecting (default 10)
    # collection
    solutions: list[dict]      # {"file", "code", "output"}
    total_files: int
    # synthesis loop
    iteration: int
    code: str
    passed: int
    total: int
    failures: list[dict]       # {"filename", "output", "reason"}
    failure_info: str | None
    status: str                # no_solutions | saved | max_iterations
