# Supplementary material for paper 41594 (PROTOGUARD)

This package has two parts.

- [`stjp-artifact/`](stjp-artifact/) is the artifact of the paper: the
  protocol tool chain, the benchmark definitions, the per-trial records behind
  every table of the original experiments, and the scripts that recompute
  those tables. Start with [`stjp-artifact/README.md`](stjp-artifact/README.md).
- [`additional/`](additional/) holds the additional experiments and analyses:
  one folder per experiment in
  [`additional/experiment/`](additional/experiment/), and one audit document.

## Where to look, by reviewer question

### Reviewer RC7s

- **W1/Q2: MPST against deterministic workflows.**
  - *C1-FSM*, a Python state machine written by an LLM without validation:
    [`additional/experiment/fsm/`](additional/experiment/fsm/).
  - *C1-MAF and C1-LangGraph*, an LLM orchestrator on Microsoft Agent
    Framework and on LangGraph:
    [`additional/experiment/maf_langraph/`](additional/experiment/maf_langraph/).
  - *Construction-time error detection*: the SDLC protocol with a removed
    notification, which nuScr rejects before any run and which fails when a
    team runs it, is in
    [`additional/experiment/defective_protocols/`](additional/experiment/defective_protocols/).
  - *Further evidence on what the check adds*:
    [`additional/experiment/drafting_rounds/`](additional/experiment/drafting_rounds/)
    (how many rounds of checker feedback an LLM needs to reach a valid
    protocol) and
    [`additional/experiment/workflow_translation/`](additional/experiment/workflow_translation/)
    (how many workflows that an LLM wrote as code the checker would accept).
- **W2: efficiency with equal weight per benchmark and model. Q3: aggregate
  uncertainty and tokens per attempt.** Both are computed from the per-trial
  records of the original trials in
  [`stjp-artifact/evidence/`](stjp-artifact/evidence/). Each record gives the
  configuration, model, grade, number of attempts and token counts of one
  trial.
- **Q1: recovery, retry limits and fairness.** The answer describes the
  runtime. The delivered and blocked messages of every trial are in the same
  records, [`stjp-artifact/evidence/`](stjp-artifact/evidence/).

### Reviewer hWvs

- **W1/Q1: novelty and stronger workflow baselines.** The same baselines and
  the same construction-time experiment as for Reviewer RC7s, W1/Q2:
  [`additional/experiment/fsm/`](additional/experiment/fsm/),
  [`additional/experiment/maf_langraph/`](additional/experiment/maf_langraph/) and
  [`additional/experiment/defective_protocols/`](additional/experiment/defective_protocols/).
- **W2/Q2: task correctness and end-to-end reliability.**
  - *React 18 with a real build and real tests* (C1-T, C3-T, C4-T, C5-T):
    [`additional/experiment/react18_build_test/`](additional/experiment/react18_build_test/).
  - *Task correctness on the original trials* of SDLC, AgenticPay and Finance:
    [`additional/experiment/task_correctness/`](additional/experiment/task_correctness/).
    It holds the program, its tables and the per-trial SDLC table.
  - *Intent fidelity of the four protocols used in the paper*, requirement by
    requirement:
    [`additional/SUPPLEMENTARY_INTENT_CONTRACT_CORRESPONDENCE.md`](additional/SUPPLEMENTARY_INTENT_CONTRACT_CORRESPONDENCE.md).
  - *Intent fidelity of protocols that an LLM drafts with checker feedback*
    (71 of the 72 accepted protocols keep the intent):
    [`additional/experiment/drafting_rounds/`](additional/experiment/drafting_rounds/).

### Reviewer cTKR

- **W1: comparison with established workflow systems.** The same baselines as
  for Reviewer RC7s, W1/Q2:
  [`additional/experiment/fsm/`](additional/experiment/fsm/) and
  [`additional/experiment/maf_langraph/`](additional/experiment/maf_langraph/).
- **Q1: C1 prompting and scheduling.** The system prompt of each of the 23
  roles under C1, their skills and the execution settings of each benchmark:
  [`stjp-artifact/evidence/c1_prompts/`](stjp-artifact/evidence/c1_prompts/).

## Contents of `additional/`

| Path | What it holds |
|---|---|
| `SUPPLEMENTARY_INTENT_CONTRACT_CORRESPONDENCE.md` | Audit of the four protocols used in the paper: each requirement of each intent, mapped to the validated protocol and to each role's contract. |
| `experiment/fsm/` | C1-FSM: the 80 controllers, the scripts, the record of each of the 720 trials and its grades. |
| `experiment/maf_langraph/` | C1-MAF and C1-LangGraph: the scripts, and the record of each of the 1,440 trials with its grade. |
| `experiment/defective_protocols/` | Defective protocols: whether nuScr rejects them, and whether a team fails when it runs them. |
| `experiment/drafting_rounds/` | Protocols drafted by an LLM: rounds of checker feedback until nuScr accepts, and whether the accepted protocol keeps the intent. |
| `experiment/workflow_translation/` | 88 workflows written by an LLM as code, translated to protocols and checked by nuScr. |
| `experiment/react18_build_test/` | React 18 migration of a real application, built and tested in an isolated container. |
| `experiment/task_correctness/` | Task correctness on the original trials: the outcome checks, their tables and the per-trial SDLC table. |

Each experiment folder has a `README.md` (the question, what is done, the
result), `approach/` (scripts and inputs) and `runs/` (the records of the
trials). Most also have a `REPORT.md` with the result tables.
