import os
from contextlib import contextmanager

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


def langgraph_callbacks() -> list:
    if not LANGFUSE_ENABLED:
        return []
    from langfuse.langchain import CallbackHandler

    return [CallbackHandler()]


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
