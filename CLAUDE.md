# ETL Pipeline with Skills Architecture

## Overview

Python ETL framework that cleans Excel files through a sequential pipeline of **skills**. Each skill is a folder with a `SKILL.md` (instructions for the model) and a deterministic `checker.py` that validates the step output. A skill runs its cached `solution.py` when it has one and falls back to an LLM agent (with a `run_python` tool) when there is no cache or the cache fails the checker.

Orchestration is **LangGraph**; optional tracing is **Langfuse**. Model calls use the OpenAI SDK (OpenAI or MiniMax via its OpenAI-compatible API).

Three offline maintenance graphs improve skills over time: **optimize** (rewrite `SKILL.md` Instructions), **generalize** (synthesize `solution.py` from test files) and **retrain** (fix `solution.py` from production failures).

## Project structure

Follows the LangGraph application structure (https://docs.langchain.com/oss/python/langgraph/application-structure): one folder per graph, each with `agent.py` + `utils/{state,nodes,tools}.py`, all registered in `langgraph.json`.

```
├── langgraph.json           # registers the 5 graphs (kept for the doc's structure; Studio is not used)
├── pyproject.toml / uv.lock / .python-version (3.12)
├── main.py                  # CLI → ETL pipeline
├── optimize.py              # CLI → optimize_graph
├── generalize.py            # CLI → generalize_graph
├── retrain.py               # CLI → retrain_graph
├── pipeline/                # ETL graph + shared library used by every graph
│   ├── agent.py             # builds graphs; exposes `graph`, `step_graph`, invoke_step, DEFAULT_SKILL_PATHS
│   ├── utils/state.py       # StepState, PipelineState
│   ├── utils/nodes.py       # step-graph nodes/routes + make_skill_node
│   ├── utils/tools.py       # TOOLS (run_python) + sandboxed exec + dispatch
│   ├── runner.py            # run_pipeline, run_graph_interactive (CLI interrupt loop)
│   ├── execution.py         # checker loading, JSON parsing, code execution, test cases, validate_code, strip_code_fences
│   ├── observability.py     # optional Langfuse integration
│   ├── config.py            # provider/model/client from env
│   ├── cache.py             # solution.py, solution.meta.json, failures.jsonl
│   ├── skill.py             # load_skill, extract_section, replace_section
│   └── validators.py        # helpers imported by skills/*/checker.py
├── optimize_graph/          # evaluate → propose → review (interrupt) → apply → evaluate …
├── generalize_graph/        # collect (via step graph) → synthesize → validate → save
├── retrain_graph/           # load → propose → validate → review (interrupt) → save
└── skills/<name>/           # SKILL.md, checker.py, solution.py, optimization/test_files/…
```

The skills, in pipeline order (`DEFAULT_SKILL_PATHS` in `pipeline/agent.py`): `detect_headers` → `detect_bottom` → `strip_totals` → `strip_empty_cols` → `extract_clean` → `export_clean`.

## Core concepts

### Pipeline state

A dict that starts as `{"excel_path": ...}`. Each step merges its JSON output into it (`PipelineState.data` uses a dict-merge reducer), e.g. `header_row`, `headers`, `data_end_row`, `excluded_rows`, `col_indices`, `rows`, `output_path`. The state is injected as `state` (plus `excel_path`) into every executed snippet and `solution.py`.

### Skills

- `SKILL.md`: optional YAML frontmatter, then `## Instructions` (the only section the code reads, via `extract_section`). Other sections such as `## Success criteria` are documentation only. The Instructions must ask for a single JSON object.
- `checker.py`: `check(output, state) -> (ok, reason)`. If `<excel>.expected.json` exists next to the file it is the sole criterion; otherwise structural validation with `pipeline.validators`.
- `solution.py`: plain script (not a function) that uses the injected `excel_path` / `state` and prints its JSON result. Generated, not hand-written.
- `optimization/test_files/`: `*.xlsx` + optional `*.expected.json` (ground truth) + `*.state.json` (prior-step state for skills that depend on earlier steps).
- Runtime files `solution.meta.json` and `failures.jsonl` are gitignored.

### Step graph (one skill)

`try_cache ─hit→ END | miss → build_prompt → llm_agent ⇄ tools → finalize → check → (retry → llm_agent) | persist → END`

- `try_cache`: run `solution.py`; if the checker passes, done. If it fails, its code and failure reason go into the prompt.
- `llm_agent`: chat completion with `tools=TOOLS`. `finalize`: a second call with `response_format={"type": "json_object"}`, then a tolerant JSON parse (strips `<think>` blocks and fences).
- `check`: runs `checker.py`. On failure or malformed JSON, `retry` appends the reason as a user message and loops while attempts remain.
- `persist`: first-time success saves the last `run_python` code as `solution.py`. Otherwise it appends to `failures.jsonl` (with the pipeline `state`) and **never overwrites an existing `solution.py`**.
- `max_attempts`: `run_pipeline` uses 3. Evaluation in optimize uses 1 so scores reflect one model answer. If a pipeline step still fails after the last attempt, the pipeline prints the reason and raises `RuntimeError`.

### Maintenance graphs

Offline tools launched by hand from the terminal; never run inside the ETL pipeline.

- **optimize**: scores the skill on its test files, asks the LLM to rewrite Instructions from the failures, shows a diff, asks for approval, saves history to `optimization/history/` and scores to `optimization/results.jsonl`.
- **generalize**: solves each test file with the step graph (`skip_cache=True`), synthesizes one script, validates it on all test files and saves it only at 100%.
- **retrain**: rewrites `solution.py` from `failures.jsonl`, validates on test files plus failing files still on disk (using their recorded state), retries with the validation errors, then asks for approval. `--yes` skips the approval; `--clear` deletes `failures.jsonl` after saving.

## Conventions

- **Human approval** = `langgraph.types.interrupt()` in a `review` node. CLIs compile `build_graph()` with `InMemorySaver` and use `run_graph_interactive`, which answers each interrupt with a terminal `Confirm.ask` and resumes with `Command(resume=...)`. The user approves in the terminal; LangGraph Studio is not used.
- `review` nodes must have no side effects: LangGraph re-runs the node from the start on resume. Put expensive work in earlier nodes.
- The `graph` objects exported by `agent.py` are compiled **without** a checkpointer. Nested graphs inherit the parent's checkpointer, so **graph state must stay checkpoint-serializable**: plain dicts and lists, never OpenAI SDK objects (assistant messages are stored via `model_dump`).
- Use absolute imports (`from pipeline.utils...`, `from retrain_graph.utils...`) in graph packages; run the CLIs from the repo root.
- LLM calls go through `pipeline.config.client` and pass `**llm_call_kwargs("<name>")` so Langfuse names the generation. Do not add `langchain-openai`.
- Langfuse is enabled only when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set; with them unset everything must work unchanged. The LangGraph `CallbackHandler` traces nodes and the `langfuse.openai` drop-in client traces generations. Use `observability.trace(...)` around top-level runs.
- Shared helpers belong in `pipeline/` (mainly `execution.py`); graph-specific helpers go in that graph's `utils/tools.py`. Don't duplicate them across graphs.
- The CLIs are thin: argument parsing, building inputs, and terminal output for interrupts. Logic lives in nodes.

## Setup and environment

- `uv sync`; run everything with `uv run python <script>.py` from the repo root.
- `.env` (loaded by `python-dotenv`, never hardcode keys): `LLM_PROVIDER` (`openai` | `minimax`), `OPENAI_API_KEY`, optional `OPENAI_MODEL` (default `gpt-5-2025-08-07`), `MINIMAX_API_KEY`, `MINIMAX_MODEL` (default `MiniMax-M2.7`), and optionally `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`.
- `input/` is gitignored (may contain sensitive spreadsheets), as are `*.expected.json`, `*.state.json` and `file_*`.

## What NOT to build

- No async/await — keep it synchronous.
- No database. Pipeline state lives in memory; the CLIs' checkpointer is in-memory.
- No web UI — CLI only.
- No parallel execution — steps, and the per-file loops in the maintenance graphs, run sequentially by design (no `Send` fan-out).
- No skill auto-discovery or model-based skill routing — the caller passes the ordered skill list explicitly.
- Don't run optimize/generalize/retrain inside the ETL pipeline; they rewrite shared artifacts and need a test set and human approval.
