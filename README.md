# ETLAI: an agent that learns not to need the LLM

ETLAI cleans messy Excel files with a **chain of skills, as many as you want**: find the header, remove the totals, drop the empty columns, and whatever you add next. Each skill runs **code it has already learned**, and when that code fails, an **agent** writes a new script. You can correct it in plain language, and approved corrections end up in the learned code.

The same skill, on the same file: **12.3 s and $0.013 with the agent, 0.06 s and $0 once learned.**

**[Try the live demo](https://etlai.agreeablewave-101c7e11.francecentral.azurecontainerapps.io)**: pick the *Marketing budget* sample, no email needed. The first visit is slower, because the app sleeps when nobody uses it.

| The learned code misses two summary rows | One sentence, and the agent fixes it |
|---|---|
| ![The review: 20 rows found, with the Q1 and Q2 summaries still mixed in](docs/review.png) | ![After the correction: rows 13 and 23 removed, 18 rows left](docs/corrected.png) |

| [1. Agent](#1-agent) | [2. Tracing and evaluation](#2-tracing-and-evaluation) | [3. Deployment](#3-deployment) |
|---|---|---|
| Flow, checks, human review, learning, safe execution | Traces, scores, evaluation | Web demo, Azure, limits and privacy |

## 1. Agent

### 1.1 Flow

The work is split into **skills**. A skill does one thing, such as finding the header or removing the totals, and a **LangGraph** graph runs them one after another. **You can chain as many as you need**: each one receives what the previous ones found, adds its own result and passes it on.

```mermaid
flowchart LR
    X([Messy Excel]) --> S1[Skill 1] -->|state| S2[Skill 2] -->|state| S3[...] -->|state| SN[Skill N] --> Y([Clean Excel])
    classDef file fill:#eef1ed,stroke:#56625b,color:#1d2621
    classDef skill fill:#d3e8dc,stroke:#1f6f50,color:#14523a
    class X,Y file
    class S1,S2,S3,SN skill
```

The project comes with six, enough to clean a spreadsheet:

| | Skill | What it does | What it passes on |
|---|---|---|---|
| 1 | `detect_headers` | Finds the header, under titles and blank rows | Header row and column names |
| 2 | `detect_bottom` | Finds where the data ends | Last row |
| 3 | `strip_totals` | Finds totals, subtotals and stray notes | Rows to leave out |
| 4 | `strip_empty_cols` | Finds empty columns | Columns to keep |
| 5 | `extract_clean` | Reads the data that is left | The clean rows |
| 6 | `export_clean` | Writes the new file | The clean Excel |
| + | *yours* | Normalize dates, convert currencies, remove duplicates... | Whatever the next one needs |

To add one, write a folder with its instructions and its checks, and put it in the list. The graph is built from that list, so nothing else changes:

```python
DEFAULT_SKILL_PATHS = [
    "skills/detect_headers",
    ...
    "skills/extract_clean",
    "skills/normalize_dates",   # yours
    "skills/export_clean",
]
```

Every skill, ours or yours, works the same way inside:

```mermaid
flowchart LR
    IN([Previous skill]) --> C["<b>1. Learned code</b><br/>milliseconds, free"]
    C --> K{"<b>2. Checker</b><br/>is it right?"}
    K -->|yes| OUT([Next skill])
    K -->|"no, and why"| A["<b>3. Agent</b><br/>explores the file,<br/>writes a script"]
    A --> S["<b>4. Sandbox</b><br/>runs the script"]
    S --> K
    classDef data fill:#eef1ed,stroke:#56625b,color:#1d2621
    classDef code fill:#d3e8dc,stroke:#1f6f50,color:#14523a
    classDef llm fill:#fde7c4,stroke:#b26a00,color:#7a4600
    class IN,OUT data
    class C,K,S code
    class A llm
```

1. **Learned code first.** If the skill already has a script, it runs without calling the model.
2. **The checker decides.** If the result is right, the next skill starts.
3. **The agent, only if needed.** It gets the reason of the failure, looks at the file with Python and writes a script.
4. **The sandbox runs that script**, and its result goes back to the checker. The agent has up to three attempts.

In the diagrams, orange is where the model is used. Green is plain code.

A new skill starts without learned code: the agent solves the first file, and the script that passes the checker becomes its learned code.

**The model decides how, the code moves the data.** The agent delivers a script, never the rows. Nothing is lost or made up on the way, and the cost doesn't grow with the file.

### 1.2 Checks

Each skill has its own checker: deterministic code that reviews every answer before the next skill starts. For example, `extract_clean` counts that no row is missing. A mistake is stopped where it happens, instead of travelling down the chain, and its reason is the hint the agent gets to fix it.

### 1.3 Human review

Before exporting, the graph stops and shows what it found, including the rows it removed. You accept it, or say what is wrong ("row 5 is a real customer") and the agent redoes that skill. The ones after it run again with the new result. The graph can wait for hours: its state is saved and the process ends.

### 1.4 Learning

Each skill learns on its own, so improving one doesn't touch the rest of the chain. A correction fixes that file at once, but never changes the learned code by itself. It becomes a labelled case, and `retrain.py` uses it to write a better version, which is saved only if it passes every past case and you approve it.

```mermaid
flowchart LR
    P["Correction:<br/>row 5 is a real customer"] --> A[Agent redoes the skill] --> C[Labelled case] --> R[Retrain rewrites<br/>the learned code] --> V{Passes every<br/>past case?}
    V -->|no| R
    V -->|yes| H[You approve it] --> L[Learned code]
    classDef data fill:#eef1ed,stroke:#56625b,color:#1d2621
    classDef code fill:#d3e8dc,stroke:#1f6f50,color:#14523a
    classDef llm fill:#fde7c4,stroke:#b26a00,color:#7a4600
    class P,H data
    class C,V,L code
    class A,R llm
```

Two more tools help: `optimize.py` improves the instructions of a skill, and `generalize.py` builds its code from examples.

### 1.5 Safe execution

A spreadsheet can hide text that tries to manipulate the model. So the code it writes runs in a separate process, on a copy of the file, with a time limit and without secrets, network or access to other files.

[More about the agent](docs/agent.md)

## 2. Tracing and evaluation

### 2.1 Traces

**Langfuse** records every run: each skill of the chain, however many there are, and for each model call its prompt, answer, tokens, cost and time. The runs of one file, with its corrections, are grouped together.

### 2.2 Scores

Each trace also says how it went: whether the checker passed, whether the model was needed and how many attempts it took, and whether the user accepted the result.

### 2.3 Evaluation

`evaluate.py` measures each skill separately, on labelled files, and compares the learned code with the agent: right answers, tokens and time. Some results of the project:

| | Before | After |
|---|---|---|
| Input tokens, 1,500-row file, agent in all six skills | 1,594,975 | **15,257** |
| Rows extracted from that file | 3 | **1,500** |
| Labelled files right when removing totals, before and after learning | 19 of 20 | **21 of 21** |
| Attempts to escape from the code runner that worked | 12 of 14 | **0 of 14** |

The first two come from the same bug, found by running the real model from end to end: the agent had to retype the data, gave up after three rows, and a checker that only looked at the format accepted it.

The learned code is right on all 81 labelled cases, but it was validated on them, so expect less on unseen layouts. That is what the agent and the review are for. Times and tokens are single runs with `gpt-6.2-sol`, not averages.

[More about tracing and evaluation](docs/tracing.md)

## 3. Deployment

### 3.1 Web demo

A chat page, made with **FastAPI** and Deep Chat: attach a file, follow each skill live, review the result and download the clean Excel. Three sample files let you try it in one click.

### 3.2 Azure

```mermaid
flowchart LR
    U[Browser] --> W[Container App<br/>web + agent]
    W <--> Q[(Queue)]
    W <--> B[(Blob: files and<br/>paused runs)]
    W --> T[(Table: usage)]
    W --> O[OpenAI]
    W --> L[Langfuse]
    classDef data fill:#eef1ed,stroke:#56625b,color:#1d2621
    classDef code fill:#d3e8dc,stroke:#1f6f50,color:#14523a
    classDef llm fill:#fde7c4,stroke:#b26a00,color:#7a4600
    class U,L data
    class W,Q,B,T code
    class O llm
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
skills/             the chain, one folder per skill: instructions, checker and learned code
retrain_graph/      fixes learned code from corrections and failures
optimize_graph/     improves a skill's instructions
generalize_graph/   builds learned code from examples
api/                the web demo
docs/               details of each part
*.py                one command per graph, plus main.py and evaluate.py
```
