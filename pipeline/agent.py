from pathlib import Path

from langchain_core.runnables.config import var_child_runnable_config
from langgraph.graph import END, START, StateGraph

from pipeline.config import MODEL, PROVIDER
from pipeline.observability import langgraph_callbacks, trace, trace_output
from pipeline.utils.nodes import (
    REVIEWABLE_SKILLS,
    build_prompt,
    check,
    execute,
    llm_agent,
    make_save_corrections,
    make_skill_node,
    persist,
    retry,
    route_after_agent,
    route_after_cache,
    route_after_check,
    route_after_tools,
    run_tools,
    try_cache,
)
from pipeline.utils.nodes import review as review_node
from pipeline.utils.state import PipelineState, StepState

DEFAULT_SKILL_PATHS = [
    "skills/detect_headers",
    "skills/detect_bottom",
    "skills/strip_totals",
    "skills/strip_empty_cols",
    "skills/extract_clean",
    "skills/export_clean",
]

# Each tool round-trip costs two supersteps (llm_agent + tools). A step normally needs 2 to 6 model calls; this allows
# about 35, so a confused or manipulated agent can't spend without limit.
STEP_RECURSION_LIMIT = 80


def build_step_graph():
    g = StateGraph(StepState)
    g.add_node("try_cache", try_cache)
    g.add_node("build_prompt", build_prompt)
    g.add_node("llm_agent", llm_agent)
    g.add_node("tools", run_tools)
    g.add_node("execute", execute)
    g.add_node("check", check)
    g.add_node("retry", retry)
    g.add_node("persist", persist)

    g.add_edge(START, "try_cache")
    g.add_conditional_edges("try_cache", route_after_cache, {"hit": END, "miss": "build_prompt"})
    g.add_edge("build_prompt", "llm_agent")
    g.add_conditional_edges("llm_agent", route_after_agent, {"tools": "tools", "execute": "execute"})
    g.add_conditional_edges("tools", route_after_tools, {"execute": "execute", "llm_agent": "llm_agent"})
    g.add_edge("execute", "check")
    g.add_conditional_edges("check", route_after_check, {"persist": "persist", "retry": "retry"})
    g.add_edge("retry", "llm_agent")
    g.add_edge("persist", END)
    return g.compile()


step_graph = build_step_graph()


def invoke_step(
    skill_content: str,
    state: dict,
    skill_path: str,
    *,
    instructions_override: str | None = None,
    skip_cache: bool = False,
    max_attempts: int = 1,
    session_code: str | None = None,
    feedback: list[str] | None = None,
) -> StepState:
    """Run one skill through the step graph and return the full final step state."""
    inputs: StepState = {
        "skill_path": str(Path(skill_path)),
        "skill_content": skill_content,
        "state": state,
        "instructions_override": instructions_override,
        "skip_cache": skip_cache,
        "max_attempts": max(1, max_attempts),
        "session_code": session_code,
        "feedback": feedback,
    }
    config = {"recursion_limit": STEP_RECURSION_LIMIT, "run_name": f"step:{Path(skill_path).name}"}

    if var_child_runnable_config.get() is not None:
        # Called from inside the pipeline graph: callbacks (Langfuse) are inherited, so the
        # step shows up nested under its pipeline node in the same trace.
        return step_graph.invoke(inputs, config=config)

    # Called outside any graph (e.g. from a script or a test): one trace per step run.
    metadata = {"skill": Path(skill_path).name, "excel_file": Path(state["excel_path"]).name}
    with trace(f"step:{metadata['skill']}", metadata=metadata, tags=[PROVIDER, MODEL]):
        result = step_graph.invoke(inputs, config={**config, "callbacks": langgraph_callbacks()})
        trace_output({"ok": result.get("ok"), "check_reason": result.get("check_reason"), "output": result.get("output")})
        return result


def build_pipeline_graph(skill_paths: list[str], max_attempts: int = 3, checkpointer=None, review: bool = False):
    """One node per skill, in order. With review=True the last skill (the export) waits for the user:

        ... ─► extract_clean ─► review (interrupt) ──export──► save_corrections ─► export_clean ─► END
                                   └──fix──► the skill the user chose, and again from there
    """
    names = [Path(p).name for p in skill_paths]
    nodes = {name: f"{i:02d}_{name}" for i, name in enumerate(names, start=1)}

    g = StateGraph(PipelineState)
    previous = START
    for i, skill_path in enumerate(skill_paths, start=1):
        name = names[i - 1]
        if review and i == len(skill_paths):
            g.add_node("review", review_node)
            g.add_node("save_corrections", make_save_corrections(skill_paths))
            g.add_edge(previous, "review")

            def route_after_review(ps: PipelineState) -> str:
                pending = ps.get("pending")
                return nodes[pending["skill"]] if pending else "save_corrections"

            fixable = [nodes[n] for n in names if n in REVIEWABLE_SKILLS]
            g.add_conditional_edges("review", route_after_review, [*fixable, "save_corrections"])
            previous = "save_corrections"
        g.add_node(nodes[name], make_skill_node(skill_path, i, len(names), max_attempts, invoke_step, names[: i - 1]))
        g.add_edge(previous, nodes[name])
        previous = nodes[name]
    g.add_edge(previous, END)
    return g.compile(checkpointer=checkpointer)


graph = build_pipeline_graph(DEFAULT_SKILL_PATHS)
