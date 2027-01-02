# ETLAI: an agent that learns not to need the LLM

ETLAI cleans messy Excel files with a **chain of skills, as many as you want**: find the header, remove the totals, drop the empty columns, and whatever you add next. Each skill runs **code it has already learned**, and when that code fails, an **agent** writes a new script. You can correct it in plain language, and approved corrections end up in the learned code.

The same skill, on the same file: **12.3 s and $0.013 with the agent, 0.06 s and $0 once learned.**

**[Try the live demo](https://etlai.agreeablewave-101c7e11.francecentral.azurecontainerapps.io)**: pick the *Marketing budget* sample, no email needed. The first visit is slower, because the app sleeps when nobody uses it.

| The learned code misses two summary rows | One sentence, and the agent fixes it |
|---|---|
| ![The review: 20 rows found, with the Q1 and Q2 summaries still mixed in](docs/review.png) | ![After the correction: rows 13 and 23 removed, 18 rows left](docs/corrected.png) |

| [1. Agent](#1-agent) | [2. Tracing and evaluation](#2-tracing-and-evaluation) | [3. Deployment](#3-deployment) |
|---|---|---|
| Flow, learning | Traces, scores, evaluation | Web demo, Azure, limits and privacy |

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

Every skill gets better with use, but **you decide when it learns**. A new skill knows nothing: on its first file the agent does the work, and the script that passes the checker is saved as its learned code. From then on, that script goes first. Sooner or later it meets a file it can't handle. If the checker notices, the failure is saved; if you notice, your correction is saved too, as a **labelled case**: the file together with its right answer. Correcting a file fixes it at once, but it doesn't change the learned code, because one sentence about one file shouldn't affect all the others. That happens later, when you run `retrain.py`: the model rewrites the script, and the new version has to get every case right, old and new, before you are asked to approve it. If it doesn't, nothing is saved. Each case stays as an exam for all future versions, so fixing today's problem can't bring back yesterday's, and each skill learns on its own, without touching the rest of the chain.

[More about the agent](docs/agent.md), including how the code it writes is kept isolated.

## 2. Tracing and evaluation

An agent rarely fails with an error. It fails with a good-looking answer that is wrong. This project has had its share, so it is built to answer three questions at any time: what happened, how it went, and whether it is getting better.

### 2.1 Traces: what happened

**Langfuse** records each run from beginning to end. A trace follows the chain skill by skill, however many there are, and shows who did the work: the learned code, in milliseconds, or the agent. When it was the agent, you can open each call to the model and read what it was asked, the script it wrote, the tokens it used, and what it cost.

![Timeline of a correction: the agent takes almost all of the 22 seconds and the $0.024, and the next skills run in milliseconds](docs/trace.png)

<sub>A correction, as Langfuse shows it. The agent redoes one skill in 22 seconds, for $0.024. The next two run on learned code, in milliseconds and for free.</sub>

One file usually leaves several traces: `etl-pipeline` until the chain stops for your review, an `etl-correction` for each thing you ask to fix, and `etl-export` when you accept. They are grouped in a session, so the whole story of a file can be read in order.

![The three traces of one file: etl-pipeline, etl-correction and etl-export](docs/session.png)

### 2.2 Scores: how it went

A trace tells what happened, but not if it was right. So every trace also carries scores, and they come from two very different judges. The **checker** is the strict one: it says whether each answer was acceptable and, if not, why. The **person** is the one that matters most: accepting a result or asking for a correction is also a score, and your sentence stays next to it.

![The score of a correction: user_accepted is False, with the comment: the Q1 and Q2 rows are quarterly summaries, not data, remove them](docs/scores.png)

<sub>Every checker had accepted this result. The person had not.</sub>

Two more numbers complete the picture: whether a skill needed the model, and how many attempts it took. Together they turn hundreds of runs into something you can filter. Which skill calls the agent most often? Which results did people reject, even though every checker was happy? Those are the next ones to improve.

### 2.3 Evaluation: is it getting better?

Traces and scores look at real runs, one by one. To know if a change helps, `evaluate.py` gives each skill an exam: files with a known right answer, solved both by the learned code and by the agent.

![Evaluation table: the learned code gets 12 of 12 right, the agent 10 of 12](docs/evaluation.png)

In this run, with three files per skill, the learned code got 12 of 12 and the agent 10 of 12. The two misses were not really the agent's fault. Its instructions said to stop before a final total, while the next skill expects to receive it and remove it. The agent did as it was told, and the exam showed that we had told it the wrong thing. One clearer sentence was enough to get both files right.

The most useful lesson came from an evaluation that looked perfect. Running the agent on a 1,500-row file, every check passed and the final Excel was correct. But one skill had passed on 3 rows out of 1,500. The agent had to copy the data by hand, gave up, and its checker only looked at the format. The last skill hid the problem by reading the original file again. Two things changed that day: the agent delivers scripts instead of data, and checkers count what they receive.

| | Before | After |
|---|---|---|
| Rows passed on, out of 1,500 | 3 | **1,500** |
| Input tokens for that file, agent in all six skills | 1,594,975 | **15,257** |
| Labelled files right when removing totals, before and after learning | 19 of 20 | **21 of 21** |

A word of caution about the numbers. The learned code is right on all 81 labelled cases, but it was validated on them, so expect less on layouts it has never seen. That is what the agent and your review are for. Times and tokens are single runs with `gpt-6.2-sol`, not averages.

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
