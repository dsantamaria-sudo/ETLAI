import os
from contextlib import contextmanager

from pipeline.utils.tools import abbreviate

LANGFUSE_ENABLED = bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))

# ETLAI_TRACE_CONTENT=0 (public demo): traces keep the steps, times, tokens, cost, scores and row numbers, but nothing
# that comes from the spreadsheet or from what the visitor wrote.
TRACE_CONTENT = os.environ.get("ETLAI_TRACE_CONTENT", "1") != "0"
_NUMBERS = {
    "header_row", "data_end_row", "excluded_rows", "col_indices", "valid_columns", "row", "row_count", "removed_count",
    "ok", "cache_hit", "skip_cache", "used_llm", "attempt", "attempts", "max_attempts", "passed", "total",
}
_LABELS = {"skill", "skills", "action", "finish_reason", "role", "type", "status"}
_CONTAINERS = {"data", "state", "output", "outputs", "steps", "pending", "messages", "headers", "rows", "code"}


def _without_content(data, **_):
    """Langfuse mask: replace every value that could hold content by its type and size."""
    if isinstance(data, dict):
        kept = {}
        for key, value in data.items():
            if str(key).startswith("langgraph_"):  # needed by the graph view
                kept[key] = value
            elif key in _NUMBERS and _is_numeric(value) or key in _LABELS and isinstance(value, str) and len(value) <= 120:
                kept[key] = value
            elif key in _CONTAINERS or key in _NUMBERS:
                kept[key] = _without_content(value) if isinstance(value, dict) or key == "steps" else _size(value)
        return kept
    if isinstance(data, list) and data and all(isinstance(item, dict) for item in data):
        return [_without_content(item) for item in data]
    return _size(data)


def _is_numeric(value) -> bool:
    values = value if isinstance(value, list) else [value]
    return all(v is None or isinstance(v, (bool, int)) for v in values)


def _size(value) -> str | None:
    if value is None:
        return None
    unit = {str: "characters", list: "items", dict: "keys"}.get(type(value))
    return f"<hidden: {len(value)} {unit}>" if unit else "<hidden>"


if LANGFUSE_ENABLED and not TRACE_CONTENT:
    from langfuse import Langfuse

    Langfuse(mask=_without_content)  # becomes the client that get_client() returns everywhere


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
    from langgraph.errors import GraphInterrupt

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
            if not TRACE_CONTENT:
                # The message of an error or of an interrupt may quote the spreadsheet.
                error = GraphInterrupt() if isinstance(error, GraphInterrupt) else RuntimeError(type(error).__name__)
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
    if not TRACE_CONTENT:
        comment = None  # quotes cells or what the user wrote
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
    hidden_error = None
    try:
        # Trace-level metadata isn't masked by the client.
        with propagate_attributes(trace_name=trace_name, metadata=metadata if TRACE_CONTENT else None, tags=tags):
            with client.start_as_current_observation(name=trace_name, as_type="chain", input=metadata):
                try:
                    yield
                except Exception as exc:
                    if TRACE_CONTENT:
                        raise
                    hidden_error = exc  # raised again below, once the span can't record its message
    finally:
        client.flush()
    if hidden_error is not None:
        raise hidden_error
