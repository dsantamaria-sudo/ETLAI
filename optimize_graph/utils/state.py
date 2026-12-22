"""State of the optimize graph."""
from typing import TypedDict


class OptimizeState(TypedDict, total=False):
    # inputs
    skill_path: str
    max_iterations: int        # default 10
    target_score: float        # default 1.0
    # evaluation
    iteration: int
    score: float
    passed: int
    total: int
    failures: list[dict]       # {"filename", "output", "reason"}
    current_instructions: str
    # proposal
    proposed_instructions: str
    diff: str
    approved: bool
    version: int
    status: str                # optimized | no_changes | rejected | max_iterations
