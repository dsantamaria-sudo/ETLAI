# ETLAI: an agent that learns not to need the LLM

ETLAI cleans messy Excel files: titles, subtotals, stray notes, empty columns. It runs **code it has already learned**, and when that code fails, an **agent** writes a new script. You can correct it in plain language, and approved corrections end up in the learned code.

The same step, on the same file: **12.3 s and $0.013 with the agent, 0.06 s and $0 once learned.**

**[Try the live demo](https://etlai.agreeablewave-101c7e11.francecentral.azurecontainerapps.io)**: pick the *Marketing budget* sample, no email needed. The first visit is slower, because the app sleeps when nobody uses it.

| The learned code misses two summary rows | One sentence, and the agent fixes it |
|---|---|
| ![The review: 20 rows found, with the Q1 and Q2 summaries still mixed in](docs/review.png) | ![After the correction: rows 13 and 23 removed, 18 rows left](docs/corrected.png) |

| [1. Agent](#1-agent) | [2. Tracing and evaluation](#2-tracing-and-evaluation) | [3. Deployment](#3-deployment) |
|---|---|---|
| Flow, checks, human review, learning, safe execution | Traces, scores, evaluation | Web demo, Azure, limits and privacy |

## 1. Agent

### 1.1 Flow

A **LangGraph** graph takes each file through six steps: find the header, find where the data ends, remove totals and notes, remove empty columns, extract the data and export it. Every step tries its learned code first, and calls the agent only if that fails.

```mermaid
flowchart LR
    I[Step] --> C[Learned code] --> K{Checker}
    K -->|passes| N[Next step]
    K -->|fails| A[Agent writes a script] --> S[Sandbox] --> K2{Checker}
    K2 -->|fails: the reason is the hint| A
    K2 -->|passes| N
```

**The model decides how, the code moves the data.** The agent delivers a script, never the rows. Nothing is lost or made up on the way, and the cost doesn't grow with the file.

### 1.2 Checks

Deterministic code reviews every answer before it is accepted. For example, it counts that no row is missing. If something is wrong, the reason goes back to the agent, which has three attempts.

### 1.3 Human review

Before exporting, the graph stops and shows what it found, including the rows it removed. You accept it, or say what is wrong ("row 5 is a real customer") and the agent redoes that step. The graph can wait for hours: its state is saved and the process ends.

### 1.4 Learning

A correction fixes that file at once, but never changes the learned code by itself. It becomes a labelled case, and `retrain.py` uses it to write a better version, which is saved only if it passes every past case and you approve it.

```mermaid
flowchart LR
    P["Correction:<br/>row 5 is a real customer"] --> A[Agent redoes the step] --> C[Labelled case] --> R[Retrain rewrites<br/>the learned code] --> V{Passes every<br/>past case?}
    V -->|no| R
    V -->|yes| H[You approve it] --> L[Learned code]
```

Two more tools help: `optimize.py` improves the instructions of a step, and `generalize.py` builds its code from examples.

### 1.5 Safe execution

A spreadsheet can hide text that tries to manipulate the model. So the code it writes runs in a separate process, on a copy of the file, with a time limit and without secrets, network or access to other files.

[More about the agent](docs/agent.md)

## 2. Tracing and evaluation

### 2.1 Traces

**Langfuse** records every run: each step, and for each model call its prompt, answer, tokens, cost and time. The runs of one file, with its corrections, are grouped together.

### 2.2 Scores

Each trace also says how it went: whether the checker passed, whether the model was needed and how many attempts it took, and whether the user accepted the result.

### 2.3 Evaluation

`evaluate.py` runs each step on labelled files and compares the learned code with the agent: right answers, tokens and time. Some results of the project:

| | Before | After |
|---|---|---|
| Input tokens, 1,500-row file, agent in all six steps | 1,594,975 | **15,257** |
| Rows extracted from that file | 3 | **1,500** |
| Labelled files right when removing totals, before and after learning | 19 of 20 | **21 of 21** |
| Attempts to escape from the code runner that worked | 12 of 14 | **0 of 14** |

The first two come from the same bug, found by running the real model from end to end: the agent had to retype the data, gave up after three rows, and a checker that only looked at the format accepted it.

The learned code is right on all 81 labelled cases, but it was validated on them, so expect less on unseen layouts. That is what the agent and the review are for. Times and tokens are single runs with `gpt-6.2-sol`, not averages.

[More about tracing and evaluation](docs/tracing.md)

## 3. Deployment

### 3.1 Web demo

A chat page, made with **FastAPI** and Deep Chat: attach a file, follow each step live, review the result and download the clean Excel. Three sample files let you try it in one click.

### 3.2 Azure

```mermaid
flowchart LR
    U[Browser] --> W[Container App<br/>web + agent]
    W <--> Q[(Queue)]
    W <--> B[(Blob: files and<br/>paused runs)]
    W --> T[(Table: usage)]
    W --> O[OpenAI]
    W --> L[Langfuse]
```

The container sleeps when nobody uses it. Nothing lives on its disk, so a review survives restarts and new versions. It reaches the storage with a managed identity, without keys.

### 3.3 Limits and privacy

Uploading a file asks for an email, and there are limits per email, per file and per day, which bound the cost. Files are deleted within two days, traces carry none of their content, and nothing a visitor does is learned.

[More about the deployment](docs/deployment.md)

## Run it locally

You need [uv](https://docs.astral.sh/uv/) and an OpenAI API key.

```bash
git clone https://github.com/dsantamaria-sudo/ETLAI.git
cd ETLAI
uv sync

# Create a .env file with this line: OPENAI_API_KEY=sk-...

uv run python -m api                 # the demo, at http://127.0.0.1:8000
uv run python main.py file.xlsx      # or the pipeline alone, without the review
```

Other settings, such as the model, MiniMax or Langfuse, are in [docs/agent.md](docs/agent.md#settings) and [docs/tracing.md](docs/tracing.md).

## Repository

```
pipeline/           the agent: graph, nodes, sandbox, tracing
skills/             one folder per step: instructions, checker and learned code
retrain_graph/      fixes learned code from corrections and failures
optimize_graph/     improves a step's instructions
generalize_graph/   builds learned code from examples
api/                the web demo
docs/               details of each part
*.py                one command per graph, plus main.py and evaluate.py
```
