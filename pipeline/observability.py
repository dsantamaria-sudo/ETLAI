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


@contextmanager
def trace(trace_name: str, *, metadata: dict | None = None, tags: list[str] | None = None):
    """Set trace-level attributes for every span created inside the block, then flush."""
    if not LANGFUSE_ENABLED:
        yield
        return

    from langfuse import get_client, propagate_attributes

    try:
        with propagate_attributes(trace_name=trace_name, metadata=metadata, tags=tags):
            yield
    finally:
        get_client().flush()
