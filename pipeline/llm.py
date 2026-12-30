"""Model calls for the step graph's agent.

Messages are always kept in Chat Completions format as plain dicts, so the graph state stays serializable.
With a reasoning effort configured the call goes through the Responses API, because OpenAI rejects
function tools + reasoning_effort in Chat Completions. The raw output items (including encrypted reasoning)
are kept under "response_items" so the model keeps its reasoning across tool turns.
"""
from typing import Any

from pipeline.config import LLM_OPTIONS, MODEL, client
from pipeline.observability import llm_call_kwargs


# Tokens used by the agent in this process; the evaluation reads the difference between two snapshots.
_usage = {"calls": 0, "input": 0, "output": 0}


def usage_snapshot() -> dict:
    return dict(_usage)


def _count(usage: Any, input_field: str, output_field: str) -> None:
    _usage["calls"] += 1
    _usage["input"] += getattr(usage, input_field, None) or 0
    _usage["output"] += getattr(usage, output_field, None) or 0


def complete(messages: list[dict], name: str, *, tools: list | None = None) -> dict:
    """Return the assistant message; it has "tool_calls" when the model wants to run tools."""
    if LLM_OPTIONS:
        return _complete_responses(messages, name, tools)
    return _complete_chat(messages, name, tools)


def _complete_chat(messages: list[dict], name: str, tools: list | None) -> dict:
    extra: dict = {}
    if tools:
        extra["tools"] = tools
    response = client.chat.completions.create(model=MODEL, messages=messages, **extra, **llm_call_kwargs(name))
    _count(getattr(response, "usage", None), "prompt_tokens", "completion_tokens")
    choice = response.choices[0]
    if choice.finish_reason == "tool_calls":
        return _tool_call_message(choice.message)
    if choice.finish_reason != "stop":
        raise RuntimeError(f"Unexpected finish_reason: {choice.finish_reason!r}")
    return {"role": "assistant", "content": choice.message.content}


def _tool_call_message(message: Any) -> dict:
    # model_dump keeps provider extras (e.g. MiniMax reasoning fields) that the next request may need.
    if hasattr(message, "model_dump"):
        return message.model_dump(exclude_none=True)
    return {
        "role": "assistant",
        "content": message.content,
        "tool_calls": [_tool_call(tc.id, tc.function.name, tc.function.arguments) for tc in message.tool_calls],
    }


def _tool_call(call_id: str, name: str, arguments: str) -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def _complete_responses(messages: list[dict], name: str, tools: list | None) -> dict:
    extra: dict = {}
    if tools:
        extra["tools"] = [{"type": "function", "strict": False, **t["function"]} for t in tools]
    response = client.responses.create(
        model=MODEL,
        input=_to_input_items(messages),
        reasoning={"effort": LLM_OPTIONS["reasoning_effort"]},
        store=False,
        include=["reasoning.encrypted_content"],
        **extra,
        **llm_call_kwargs(name),
    )
    _count(response.usage, "input_tokens", "output_tokens")
    if response.status != "completed":
        raise RuntimeError(f"Unexpected response status: {response.status!r} ({response.incomplete_details})")

    message: dict = {
        "role": "assistant",
        "content": response.output_text,
        "response_items": [item.model_dump(exclude_none=True) for item in response.output],
    }
    calls = [_tool_call(i.call_id, i.name, i.arguments) for i in response.output if i.type == "function_call"]
    if calls:
        message["tool_calls"] = calls
    return message


def _to_input_items(messages: list[dict]) -> list[dict]:
    items: list[dict] = []
    for m in messages:
        if "response_items" in m:
            items.extend(m["response_items"])
        elif m["role"] == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": m["content"]})
        else:
            items.append({"role": m["role"], "content": m["content"]})
    return items
