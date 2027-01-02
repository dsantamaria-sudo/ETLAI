# Tracing and evaluation

What happened in each run, and whether it was right. [Back to the README](../README.md)

## Langfuse

Set the keys in `.env` to turn it on. Without them, everything works the same and nothing is sent.

```env
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_BASE_URL=https://cloud.langfuse.com
```

A trace has one level per skill, and inside it the nodes of its graph. Each model call shows its prompt, answer, tokens and cost.

| Trace | When |
|---|---|
| `etl-pipeline` | A run of `main.py`, or of the demo until the review |
| `etl-correction` | Demo: each correction |
| `etl-export` | Demo: the user accepts |
| `retrain`, `optimize`, `generalize` | The learning tools |
| `step:<skill>` | One skill on its own, as in `evaluate.py --solver llm` |

The traces of one file in the demo share a session.

### Scores

| Score | On | Meaning |
|---|---|---|
| `checker_passed` | node | The checker accepted the answer. If not, the comment says why |
| `used_llm`, `llm_attempts` | skill | Whether the agent was needed, and its attempts |
| `pipeline_ok`, `llm_steps` | trace | The run finished, and how many steps needed the agent |
| `user_accepted` | trace | The user accepted the result or asked for a correction |

### File content

Traces include the content of the files, so only turn them on for data you can send to Langfuse. With `ETLAI_TRACE_CONTENT=0`, which the public demo uses, they keep the steps, times, tokens, cost, scores and row numbers, but no cells, file names, prompts or user comments.

## Evaluation

```bash
uv run python evaluate.py                                   # learned code only, free
uv run python evaluate.py --solver both --out results.md    # against the agent, calls the model
uv run python evaluate.py skills/strip_totals --solver llm --files file_1 file_10
```

It runs each skill on its [labelled files](agent.md#learning) and reports right answers, model calls, tokens and seconds per file. Add `--price-in` and `--price-out`, in USD per million tokens, to get the cost.

The agent gets a single attempt here. With retries, the checker's hints would give away the right answer.
