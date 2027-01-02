"""Public entry points. The graphs are built in pipeline.agent (LangGraph)."""
import uuid
from pathlib import Path
from typing import Callable

from langgraph.types import Command

from .config import MODEL, PROVIDER
from .agent import build_pipeline_graph
from .observability import langgraph_callbacks, score, session, trace, trace_output


# One trace per run: until the review, then one for each reply.
TRACE_NAMES = {None: "etl-pipeline", "fix": "etl-correction", "export": "etl-export"}

OnUpdate = Callable[[str | None, str, dict], None]


def run_pipeline(
    excel_path: str, skill_paths: list[str], max_retries: int = 3, on_update: OnUpdate | None = None
) -> dict:
    """Run every skill on the file and return the final state. See _stream for on_update."""
    graph = build_pipeline_graph(skill_paths, max_attempts=max_retries)
    final, _ = _stream(graph, {"data": {"excel_path": excel_path}}, {}, excel_path, skill_paths, on_update)
    return final


def run_reviewed(
    excel_path: str,
    skill_paths: list[str],
    checkpointer,
    thread_id: str,
    reply: dict | None = None,
    max_retries: int = 3,
    on_update: OnUpdate | None = None,
) -> tuple[dict, dict | None]:
    """Run the pipeline until it needs the user's review, or until the end. Returns (state, review payload or None).

    To continue, call it again with the user's reply (see the review node) and the same checkpointer and thread_id.
    With a persistent checkpointer that can happen in another process, hours later.
    """
    graph = build_pipeline_graph(skill_paths, max_attempts=max_retries, checkpointer=checkpointer, review=True)
    inputs = {"data": {"excel_path": excel_path}} if reply is None else Command(resume=reply)
    config = {"configurable": {"thread_id": thread_id}}
    with session(thread_id):
        return _stream(graph, inputs, config, excel_path, skill_paths, on_update, reply)


def _stream(
    graph, inputs, config: dict, excel_path: str, skill_paths: list[str], on_update: OnUpdate | None, reply: dict | None = None
) -> tuple[dict, dict | None]:
    """Run the graph in one trace. Returns (final data, interrupt payload or None).

    on_update(parent, node, update) is called live as each graph node finishes: parent is None for a whole skill
    and the skill's node name for the inner steps of its graph (try_cache, check, retry...).
    """
    metadata = {"excel_file": Path(excel_path).name, "skills": ",".join(Path(p).name for p in skill_paths)}
    if reply is not None:
        metadata["reply"] = reply
    name = TRACE_NAMES[reply.get("action") if reply else None]
    with trace(name, metadata=metadata, tags=[PROVIDER, MODEL]):
        if reply is not None:
            score("user_accepted", reply.get("action") == "export", comment=reply.get("text"), whole_trace=True)
        final: dict = {}
        payload = None
        try:
            for namespace, mode, chunk in graph.stream(
                inputs,
                config={**config, "callbacks": langgraph_callbacks(), "run_name": name},
                stream_mode=["updates", "values"],
                subgraphs=True,
            ):
                parent = namespace[0].split(":")[0] if namespace else None
                if mode == "values":
                    if parent is None:
                        final = chunk
                    continue
                for node, update in chunk.items():
                    if node == "__interrupt__":
                        payload = update[0].value
                    elif on_update is not None:
                        on_update(parent, node, update or {})
        except Exception as exc:
            score("pipeline_ok", False, comment=str(exc), whole_trace=True)
            raise
        if payload is None:
            score("pipeline_ok", True, whole_trace=True)
            score("llm_steps", sum(step["used_llm"] for step in final["steps"]), whole_trace=True)
        trace_output(payload or final["data"])
    return final["data"], payload


def run_graph_interactive(graph, inputs: dict, on_interrupt, *, trace_name: str, metadata: dict | None = None) -> dict:
    """Invoke a graph that may pause on interrupt(); answer each pause with on_interrupt(payload) and resume.

    The graph must be compiled with a checkpointer (an InMemorySaver is enough for a CLI run).
    """
    config = {"configurable": {"thread_id": str(uuid.uuid4())}, "callbacks": langgraph_callbacks(), "run_name": trace_name}
    with trace(trace_name, metadata=metadata, tags=[PROVIDER, MODEL]):
        result = graph.invoke(inputs, config=config)
        while result.get("__interrupt__"):
            answer = on_interrupt(result["__interrupt__"][0].value)
            result = graph.invoke(Command(resume=answer), config=config)
        trace_output({k: result.get(k) for k in ("status", "passed", "total", "score", "iteration") if k in result})
    return result
