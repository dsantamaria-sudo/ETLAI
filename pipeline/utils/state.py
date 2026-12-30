"""Graph state definitions."""
import operator
from typing import Annotated, TypedDict


class StepState(TypedDict, total=False):
    # inputs
    skill_path: str
    skill_content: str
    state: dict
    instructions_override: str | None
    skip_cache: bool
    max_attempts: int
    # cache phase
    solution_code: str | None
    cache_hit: bool
    failure_reason: str | None
    failure_code_error: str | None
    failure_checker_error: str | None
    # agent phase
    messages: list
    finish_reason: str
    attempt: int
    submitted_code: str | None   # script delivered through submit_solution
    # results
    output: dict | None
    ok: bool
    check_reason: str
    last_code: str | None


def merge_dicts(left: dict, right: dict) -> dict:
    return {**(left or {}), **(right or {})}


class PipelineState(TypedDict):
    data: Annotated[dict, merge_dicts]
    steps: Annotated[list, operator.add]   # one {"skill", "used_llm", "attempts"} per finished skill
