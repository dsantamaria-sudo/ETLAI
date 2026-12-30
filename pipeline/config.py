import os

from .observability import openai_client_class

OpenAI = openai_client_class()

PROVIDER = os.environ.get("LLM_PROVIDER", "openai").lower()

if PROVIDER == "minimax":
    MODEL = os.environ.get("MINIMAX_MODEL", "MiniMax-M2.7")
    client = OpenAI(
        base_url="https://api.minimax.io/v1",
        api_key=os.environ["MINIMAX_API_KEY"],
    )
else:
    MODEL = os.environ.get("OPENAI_MODEL", "gpt-5-2025-08-07")
    client = OpenAI()

# Extra options for every chat completion (OpenAI reasoning models only; unset = model default).
_effort = os.environ.get("OPENAI_REASONING_EFFORT")
LLM_OPTIONS = {"reasoning_effort": _effort} if _effort and PROVIDER != "minimax" else {}
