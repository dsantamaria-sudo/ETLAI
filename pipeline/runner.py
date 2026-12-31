"""Public entry points. The graphs are built in pipeline.agent (LangGraph)."""
from pathlib import Path
from typing import Callable

from .config import MODEL, PROVIDER
from .agent import build_pipeline_graph
from .observability import langgraph_callbacks, score, trace, trace_output


def run_pipeline(
    excel_path: str,
    skill_paths: list[str],
    max_retries: int = 3,
    on_update: Callable[[str | None, str, dict], None] | None = None,
) -> dict:
    """Run every skill on the file and return the final state.

    on_update(parent, node, update) is called live as each graph node finishes: parent is None for a whole skill
    and the skill's node name for the inner steps of its graph (try_cache, check, retry...).
    """
    graph = build_pipeline_graph(skill_paths, max_attempts=max_retries)
    with trace(
        "etl-pipeline",
        metadata={"excel_file": Path(excel_path).name, "skills": ",".join(Path(p).name for p in skill_paths)},
        tags=[PROVIDER, MODEL],
    ):
        try:
            final: dict = {}
            for namespace, mode, chunk in graph.stream(
                {"data": {"excel_path": excel_path}},
                config={"callbacks": langgraph_callbacks(), "run_name": "etl-pipeline"},
                stream_mode=["updates", "values"],
                subgraphs=True,
            ):
                parent = namespace[0].split(":")[0] if namespace else None
                if mode == "values":
                    if parent is None:
                        final = chunk
                elif on_update is not None:
                    for node, update in chunk.items():
                        on_update(parent, node, update or {})
        except Exception as exc:
            score("pipeline_ok", False, comment=str(exc), whole_trace=True)
            raise
        score("pipeline_ok", True, whole_trace=True)
        score("llm_steps", sum(step["used_llm"] for step in final["steps"]), whole_trace=True)
        trace_output(final["data"])
    return final["data"]


def run_graph_interactive(graph, inputs: dict, on_interrupt, *, trace_name: str, metadata: dict | None = None) -> dict:
    """Invoke a graph that may pause on interrupt(); answer each pause with on_interrupt(payload) and resume.

    The graph must be compiled with a checkpointer (an InMemorySaver is enough for a CLI run).
    """
    import uuid

    from langgraph.types import Command

    config = {"configurable": {"thread_id": str(uuid.uuid4())}, "callbacks": langgraph_callbacks(), "run_name": trace_name}
    with trace(trace_name, metadata=metadata, tags=[PROVIDER, MODEL]):
        result = graph.invoke(inputs, config=config)
        while result.get("__interrupt__"):
            answer = on_interrupt(result["__interrupt__"][0].value)
            result = graph.invoke(Command(resume=answer), config=config)
        trace_output({k: result.get(k) for k in ("status", "passed", "total", "score", "iteration") if k in result})
    return result
