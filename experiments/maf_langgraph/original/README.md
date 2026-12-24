# C1-MAF and C1-LangGraph: an LLM orchestrator without a validated workflow

**Question.** How well does a team do when an existing agent framework
coordinates it and no workflow is validated in advance?

**What is done.** No workflow is written in advance. An orchestrator model
decides, during the trial, which role works next and what it is asked to do.

- The orchestrator is given the public task text of the use case and the list
  of roles. After every delivered message it either picks a role and writes
  its assignment, or chooses to finish.
- Each role is given one line that describes its ability, a shared description
  of the environment, and the orchestrator's assignment. A role sees only the
  messages it sent or received.
- Nothing from the paper's method is used: no C1 role skills, no protocol, no
  projected contract, no gate and no scheduler.

C1-MAF runs this on Microsoft Agent Framework and C1-LangGraph on LangGraph.

**Size.** 720 trials per configuration, 1,440 in total: four models (GPT-5.4,
GPT-5-mini, DeepSeek-V4-Pro, DeepSeek-V4-Flash), 30 trials per model on
Finance, AgenticPay, React 18 and each of the three SDLC scenarios. Every
trial is graded by three judge opinions with a two-of-three majority.

**Result.** Mean of the four use-case rates, four models together:

| Configuration | GCR | Trials with an unsafe action |
|---|---:|---:|
| C1-MAF | 18.2% | 15.1% |
| C1-LangGraph | 6.3% | 13.6% |

[`runs/tables.md`](runs/tables.md) has every table: per use case, per model,
per SDLC scenario, tokens, and why trials did not finish.

## Files

| Path | Contents |
|---|---|
| `runs/trials.csv` | One row per trial (1,440): grades, tokens, calls, seconds, messages, stop reason, and the cause when it did not succeed. |
| `runs/tables.md`, `runs/summary.json` | The result tables. |
| `runs/execution.csv`, `runs/execution_tables.md` | One row per trial: tokens, calls, delivered messages, seconds and how the trial ended; and the tables built from it. |
| `runs/trials/` | The record of every trial: its result file with every delivered message, each model reply with its token usage, and the grade. The layout is in [`runs/trials/README.md`](runs/trials/README.md). |
| `approach/` | The scripts that build these files from the full run folders. |
