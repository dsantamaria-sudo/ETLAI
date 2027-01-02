# ETLAI: an agent that learns not to need the LLM

ETLAI cleans messy Excel files with a **chain of skills, as many as you want**: find the header, remove the totals, drop the empty columns, and whatever you add next. Each skill runs **code it has already learned**, and when that code fails, an **agent** writes a new script. You can correct it in plain language, and approved corrections end up in the learned code.

The same skill, on the same file: **12.3 s and $0.013 with the agent, 0.06 s and $0 once learned.**

**[Try the live demo](https://etlai.agreeablewave-101c7e11.francecentral.azurecontainerapps.io)**: pick the *Marketing budget* sample, no email needed. The first visit is slower, because the app sleeps when nobody uses it.

| The learned code misses two summary rows | One sentence, and the agent fixes it |
|---|---|
| ![The review: 20 rows found, with the Q1 and Q2 summaries still mixed in](docs/review.png) | ![After the correction: rows 13 and 23 removed, 18 rows left](docs/corrected.png) |

| [1. Agent](#1-agent) | [2. Tracing and evaluation](#2-tracing-and-evaluation) | [3. Deployment](#3-deployment) |
|---|---|---|
| Flow, learning, safe execution | Traces, scores, evaluation | Web demo, Azure, limits and privacy |

## 1. Agent

### 1.1 Flow

Take the *Marketing budget* file of the demo. Anyone can read it, but a program can't use it: there is a title on top, the header is in row 3, and two quarterly summaries sit among the months. Cleaning it is not one problem, it is several small ones. So that is how the work is organized: each small problem is a **skill**, and the skills form a chain. **A chain as long as you need.** The first skill looks for the header and finds it in row 3. It passes that on to the second, which now knows where the data starts and looks for where it ends: row 23. The third one searches between those two rows for totals and notes, and so on. Each skill receives what the others found, adds its own piece and hands it over, until the last one writes the clean file.

```mermaid
flowchart TB
    X([Messy Excel]) --> chain
    subgraph chain ["The chain: as many skills as you need"]
        direction LR
        S1[Skill 1] --> S2[Skill 2] --> S3[Skill 3] --> S4[...] --> SN[Skill N]
    end
    chain --> R{{You review the result}}
    R -->|fix a skill| chain
    R -->|looks good| Y([Clean Excel])
    classDef data fill:#eef1ed,stroke:#56625b,color:#1d2621
    classDef code fill:#d3e8dc,stroke:#1f6f50,color:#14523a
    class X,Y,R data
    class S1,S2,S3,S4,SN code
    style chain fill:none,stroke:#1f6f50,stroke-dasharray:5 4
```

[Six skills](#appendix-a-included-skills) come included, but nothing in the design depends on that number. A **LangGraph** graph is built from a list, and **you can chain as many as you want**.

**Inside each skill, the cheap way goes first.** All of them, ours or yours, work the same way. If the skill already knows how to do its job, it has a script for it, its learned code. That script runs in milliseconds and costs nothing. Then a checker, which is also plain code, decides if the result makes sense. For example, the one of `extract_clean` counts that no row is missing. If it does, the next skill starts, and the model has not been called at all. Most of the time, the story ends here.

```mermaid
flowchart LR
    IN([Previous skill]) --> C["<b>Learned code</b><br/>milliseconds, free"]
    C --> K{"<b>Checker</b><br/>is it right?"}
    K -->|yes| OUT([Next skill])
    K -->|"no, and why"| A["<b>Agent</b><br/>explores the file,<br/>writes a script"]
    A --> S["<b>Sandbox</b><br/>runs the script"]
    S --> K
    classDef data fill:#eef1ed,stroke:#56625b,color:#1d2621
    classDef code fill:#d3e8dc,stroke:#1f6f50,color:#14523a
    classDef llm fill:#fde7c4,stroke:#b26a00,color:#7a4600
    class IN,OUT data
    class C,K,S code
    class A llm
```

<sub>In all the diagrams, orange is where the model is used. Green is plain code.</sub>

**When that is not enough, the agent steps in.** It works like an analyst with an unfamiliar file. It reads why the learned code failed, opens the spreadsheet with Python, looks at a few rows, tests an idea. When it understands the problem, it doesn't answer with the data: it delivers a **script**. That script runs in a sandbox and its result goes back to the same checker. If it is still wrong, the agent gets the reason and tries again, up to three times.

This is the idea behind the whole project: **the model decides how, the code moves the data.** The agent never copies a single cell, so it can't lose or invent any, and the tokens it uses don't grow with the number of rows.

**And you have the last word.** A checker can tell that a result is well formed, but not that it is what you wanted. Some things only a person knows: that a row is a summary and not data, or that an almost empty one is a real customer.

So, before writing the clean file, the chain stops and shows you what it found, including what it left out. If it looks good, you accept it. If not, you point at the part that is wrong and explain it in your own words. The agent redoes that skill with your explanation, the skills after it run again, and the chain shows you the new result. You can repeat this until it is right.

There is no hurry to answer. The chain saves its state and can wait for hours.

### 1.2 Learning

Learned code is only as good as the files it has seen. Sooner or later one arrives that it doesn't understand. This is what happened with one of our test files.

**A customer disappears.** Dyna was a customer in a sales list, with a name, a date, a quantity and nothing else. To `strip_totals`, a row that empty looked like something left over, so it removed it together with the real total. The checker had no reason to complain: the answer was well formed. But the review showed the removed rows, and there was Dyna. The correction took one sentence:

> Row 5 is a real customer with incomplete data, don't remove it.

**Now, the file is fixed.** Fifteen seconds later, Dyna was back and the total was still out. The agent didn't just spare row 5. It wrote a rule: an almost empty row is only left out if its content doesn't fit the columns.

```mermaid
flowchart LR
    P([Your correction]) --> A[Agent redoes<br/>that skill] --> N[The next skills<br/>run again] --> Q{{You review}} --> Y([This file is right])
    Q -.->|accepted| C[(New labelled case)]
    classDef data fill:#eef1ed,stroke:#56625b,color:#1d2621
    classDef code fill:#d3e8dc,stroke:#1f6f50,color:#14523a
    classDef llm fill:#fde7c4,stroke:#b26a00,color:#7a4600
    class P,Q,Y data
    class N,C code
    class A llm
```

The learned code was still the same, and that is on purpose: one sentence about one file shouldn't change what happens to all the others. What stayed was a **labelled case**, the file together with its right answer.

**Later, the lesson becomes permanent.** That is the job of `retrain.py`. It asks the model for a better version of the learned code and tests it on every case seen so far, not only on the new one.

```mermaid
flowchart LR
    C[(All the<br/>labelled cases)] --> R[Model rewrites<br/>the learned code] --> V{Passes<br/>them all?}
    V -->|"no, and why"| R
    V -->|yes| H{{You approve}} --> L[New learned code]
    classDef data fill:#eef1ed,stroke:#56625b,color:#1d2621
    classDef code fill:#d3e8dc,stroke:#1f6f50,color:#14523a
    classDef llm fill:#fde7c4,stroke:#b26a00,color:#7a4600
    class H data
    class C,V,L code
    class R llm
```

It is a good thing that it does. The first time, the new code saved Dyna and broke five other files, so it was thrown away and nothing changed. The model was missing context: it knew which rows were wrong, but not what was in them. Once it could see them, it got all 21 cases right, and only then did it ask for approval.

**Next time, nobody notices.** The same file now goes through with learned code alone, without the agent and without a correction. And Dyna stays among the cases that every future version has to pass.

Each skill learns this way on its own, so improving one doesn't touch the rest of the chain. It doesn't always take a person, either: when a checker rejects the learned code, that failure is kept for `retrain.py` too. Two more tools work on the same cases: `optimize.py` improves the instructions of a skill, and `generalize.py` builds its code from scratch.

### 1.3 Safe execution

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

## Appendix A. Included skills

In the order they run:

| | Skill | What it does | What it passes on |
|---|---|---|---|
| 1 | `detect_headers` | Finds the header, under titles and blank rows | Header row and column names |
| 2 | `detect_bottom` | Finds where the data ends | Last row |
| 3 | `strip_totals` | Finds totals, subtotals and stray notes | Rows to leave out |
| 4 | `strip_empty_cols` | Finds empty columns | Columns to keep |
| 5 | `extract_clean` | Reads the data that is left | The clean rows |
| 6 | `export_clean` | Writes the new file | The clean Excel |
| + | *yours* | Normalize dates, convert currencies, remove duplicates... | Whatever the next one needs |

## Appendix B. Adding a skill

1. Create a folder in `skills/` with two files:
   - `SKILL.md`: what the skill must do, in plain English, and the JSON it must return.
   - `checker.py`: a function that says whether an answer is right and, if not, why.
2. Add it to the list in `pipeline/agent.py`, after the skills whose results it needs:

   ```python
   DEFAULT_SKILL_PATHS = [
       "skills/detect_headers",
       ...
       "skills/extract_clean",
       "skills/normalize_dates",   # yours
       "skills/export_clean",
   ]
   ```

That's all. The graph is built from the list, and there is no limit. On the first file the agent does the work, and the script that passes the checker becomes the learned code of your skill.

There is a complete example in [docs/agent.md](docs/agent.md#adding-a-skill).
