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
    session_code: str | None     # script already accepted for this file; replaces solution.py
    feedback: list[str] | None   # user corrections to apply: the agent runs even if the cached code passes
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


class PipelineState(TypedDict, total=False):
    data: Annotated[dict, merge_dicts]      # everything found so far
    steps: Annotated[list, operator.add]    # one {"skill", "used_llm", "attempts"} per skill run
    outputs: Annotated[dict, merge_dicts]   # skill -> its own output, to rebuild the input of any step
    # human review (only with build_pipeline_graph(review=True))
    code: Annotated[dict, merge_dicts]      # skill -> script the agent wrote for this file
    feedback: Annotated[dict, merge_dicts]  # skill -> corrections already applied
    pending: dict | None                    # {"skill", "text"}: correction to apply now
    notice: str | None                      # why the last correction could not be applied
