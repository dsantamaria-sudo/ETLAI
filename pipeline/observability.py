import os
from contextlib import contextmanager

from pipeline.utils.tools import abbreviate

LANGFUSE_ENABLED = bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


def openai_client_class():
    if LANGFUSE_ENABLED:
        from langfuse.openai import OpenAI
    else:
        from openai import OpenAI
    return OpenAI


def llm_call_kwargs(name: str) -> dict:
    """Extra kwargs for client.chat.completions.create: names the generation in Langfuse."""
    return {"name": name} if LANGFUSE_ENABLED else {}


def _quiet_handler():
    """Langfuse handler that hides LangGraph plumbing: routing functions and the wrapper run of each graph.

    Graphs always run inside trace() or inside a skill node, so their own wrapper would only repeat that level.
    Children of a hidden run are attached to its nearest visible ancestor.
    """
    from langfuse.langchain import CallbackHandler

    class QuietHandler(CallbackHandler):
        def __init__(self):
            super().__init__()
            self._hidden: dict = {}  # run_id -> parent_run_id

        def _visible(self, run_id):
            while run_id in self._hidden:
                run_id = self._hidden[run_id]
            return run_id

        def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kwargs):
            name = kwargs.get("name") or ""
            if parent_run_id is None or name.startswith(("route_after_", "step:")):
                self._hidden[run_id] = parent_run_id
                return None
            parent = self._visible(parent_run_id)
            if parent is None:
                kwargs.pop("tags", None)  # Langfuse would copy LangGraph's "graph:step:N" to the whole trace
            return super().on_chain_start(serialized, inputs, run_id=run_id, parent_run_id=parent, **kwargs)

        def on_chain_end(self, outputs, *, run_id, parent_run_id=None, **kwargs):
            if run_id in self._hidden:
                return None
            return super().on_chain_end(outputs, run_id=run_id, parent_run_id=self._visible(parent_run_id), **kwargs)

        def on_chain_error(self, error, *, run_id, parent_run_id=None, **kwargs):
            if run_id in self._hidden:
                return None
            return super().on_chain_error(error, run_id=run_id, parent_run_id=self._visible(parent_run_id), **kwargs)

    return QuietHandler()


def langgraph_callbacks() -> list:
    return [_quiet_handler()] if LANGFUSE_ENABLED else []


def trace_url() -> str | None:
    """Link to the current trace in Langfuse, or None when tracing is off or the link can't be built."""
    if not LANGFUSE_ENABLED:
        return None
    from langfuse import get_client

    try:
        return get_client().get_trace_url()
    except Exception:  # noqa: BLE001 - a missing link must never break a run
        return None


def trace_output(value) -> None:
    """Set the output shown on the current trace's root span (long values abbreviated). No-op without Langfuse."""
    if LANGFUSE_ENABLED:
        from langfuse import get_client

        get_client().update_current_span(output=abbreviate(value))


def score(name: str, value: bool | float, *, comment: str | None = None, whole_trace: bool = False) -> None:
    """Attach a score to the current span (a graph node) or to the whole trace. No-op without Langfuse."""
    if not LANGFUSE_ENABLED:
        return
    from langfuse import get_client

    client = get_client()
    send = client.score_current_trace if whole_trace else client.score_current_span
    data_type = "BOOLEAN" if isinstance(value, bool) else "NUMERIC"
    send(name=name, value=float(value), data_type=data_type, comment=comment[:500] if comment else None)


@contextmanager
def session(session_id: str):
    """Group every trace created inside the block under one Langfuse session."""
    if not LANGFUSE_ENABLED:
        yield
        return
    from langfuse import propagate_attributes

    with propagate_attributes(session_id=session_id):
        yield


@contextmanager
def trace(trace_name: str, *, metadata: dict | None = None, tags: list[str] | None = None):
    """One trace with a root span and trace-level attributes for everything inside the block, then flush."""
    if not LANGFUSE_ENABLED:
        yield
        return

    from langfuse import get_client, propagate_attributes

    client = get_client()
    try:
        with propagate_attributes(trace_name=trace_name, metadata=metadata, tags=tags):
            with client.start_as_current_observation(name=trace_name, as_type="chain", input=metadata):
                yield
    finally:
        client.flush()
