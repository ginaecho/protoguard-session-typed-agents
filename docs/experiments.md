# Experiments

Every experiment of the paper: the question it answers, what was done, how large it is, what came
out, and where its data is. Terms are explained in the [Glossary](glossary.md). The commands that
rebuild each number are listed in [Reproduce the paper](reproduce.md).

## Contents

- [The four questions](#the-four-questions)
- [All experiments at a glance](#all-experiments-at-a-glance)
- [Common set-up](#common-set-up)
- [Main evaluation: C1 to C5](#main-evaluation-c1-to-c5)
- [Baselines without a validated workflow](#baselines-without-a-validated-workflow)
- [Would the written workflows pass validation?](#would-the-written-workflows-pass-validation)
- [A faulty protocol that testing does not expose](#a-faulty-protocol-that-testing-does-not-expose)
- [Drafting rounds](#drafting-rounds)
- [React 18 with a real build and real tests](#react-18-with-a-real-build-and-real-tests)
- [Task correctness](#task-correctness)
- [Further analyses](#further-analyses)
- [The small protocols of Figure 1](#the-small-protocols-of-figure-1)
- [What is not in this repository](#what-is-not-in-this-repository)

## The four questions

| | Question | Answered by |
|---|---|---|
| RQ1 | Does protocol-governed execution make coordination more correct and safer? | [Main evaluation](#main-evaluation-c1-to-c5) |
| RQ2 | Does it save tokens and time? | [Main evaluation](#main-evaluation-c1-to-c5), [Further analyses](#further-analyses) |
| RQ3 | Which mechanism brings which gain? | [Main evaluation](#main-evaluation-c1-to-c5): each configuration adds one mechanism |
| RQ4 | How does it compare with a state machine or an agent framework without a validated protocol? | [Baselines](#baselines-without-a-validated-workflow) |

## All experiments at a glance

All folders are under [`experiments/`](../experiments/). "Trials" are recorded runs with a model; you
can inspect every one of them offline.

| Folder | Experiment | Trials | In the paper |
|---|---|---:|---|
| `main_evaluation` | C1 to C5 on four benchmarks and four models | 3,566 | Section 5, Appendices D to F |
| `fsm` | C1-FSM: a state machine written by an LLM | 720 (+80 superseded) | Section 5.4, Appendix H |
| `maf_langgraph` | C1-MAF and C1-LangGraph: an LLM orchestrator | 1,440 | Section 5.4, Appendix H |
| `workflow_translation` | The LLM-written workflows, checked by nuScr | 88 workflows | Appendix H |
| `defective_protocols` | Protocols with a planted fault, run by a team | 900 | Appendix H |
| `drafting_rounds` | Rounds of nuScr feedback until a draft is valid | 80 episodes | supports Section 4.1 |
| `react18_build_test` | React 18 on real code with a real build and tests | 120 | Appendix I |
| `task_correctness` | Is a successful trial also right? | uses `main_evaluation` | Appendix J |
| `analyses.py` | Uncertainty, equal weights, cost per attempt | uses `main_evaluation` | Appendix J |
| `figure_protocols` | The small protocols behind Figure 1 | none | Appendix C |

## Common set-up

- **Models.** GPT-5.4, GPT-5-mini, DeepSeek-V4-Pro and DeepSeek-V4-Flash: a large and a small model
  from a closed and an open-weight family. The aim is to see whether the effect holds across models,
  not to rank models.
- **Trials.** 30 per benchmark, model and configuration. SDLC has three scenarios, so 90.
- **Same conditions.** Within a benchmark, all configurations share the task, the roles, the review
  material and the limits. Only the mechanism under test changes.
- **Failures count.** A trial that ends in an error or a time limit is a failed trial, not a missing one.
- **Cost.** Tokens and time cover the runs. Writing and validating the protocol happens once, before
  all trials, and is not included.
- **Where the trials ran.** SDLC, Finance and AgenticPay ran in cloud-hosted containers, React 18
  through a hosted agent service. [`protoguard/runtime.py`](../protoguard/runtime.py) is the same
  loop for any chat model.

## Main evaluation: C1 to C5

**Question.** What does each mechanism add: the global protocol as text (C2), each role's local
contract as text (C3), the gate (C4), the scheduler (C5)?

**Result, with equal weight for each of the 16 benchmark-model combinations:**

| | GCG | GCR | Catastrophic trials | Median time | Tokens per success (pooled) |
|---|---:|---:|---:|---:|---:|
| C1 no protocol | 5.5% | 4.1% | 50.7% | 249.6 s | 3,492,995 |
| C2 global protocol | 88.3% | 82.6% | 1.7% | 175.1 s | 291,680 |
| C3 local projection | 83.3% | 76.7% | 1.5% | 176.1 s | 124,415 |
| C4 + enforcement | 98.0% | 98.0% | 0.2% | 145.6 s | 74,442 |
| C5 + scheduling | 99.0% | 98.9% | 0% | 47.5 s | 23,968 |

**How to read it.**

- **A protocol as text helps but does not bind.** C2 and C3 complete far more often than C1, yet they
  still deliver thousands of messages that break the protocol (3,535 and 7,901 in SDLC alone).
- **The gate makes the contract binding.** From C3 to C4, GCR rises by 21.3 points and no violation is
  delivered any more.
- **The scheduler saves cost.** From C4 to C5 the completion rate hardly changes, the time falls by
  two thirds, and the tokens per success fall by about two thirds as well.

**Per benchmark.** [Reproduce the paper](reproduce.md#tables-4-to-9-the-main-evaluation) prints every
table. Some points:

- *SDLC.* GCR 4.7% (C1) to 95.6% (C5). The gate blocked 3,908 proposals under C4 and only 29 under C5.
- *Finance.* GCR 5.8% to 100%. C1 had 25 catastrophic trials (a report without approval or audit),
  C4 and C5 none.
- *AgenticPay.* Under C1, 98 of 120 trials were catastrophic, 93 of them because the team froze in the
  circular wait. With a validated protocol, even as text, the deadlock is gone.
- *React 18.* Under C1 no trial ended with one proper completion. With the protocol, nearly every
  trial did.

**Data.** `experiments/main_evaluation/traces/<benchmark>.jsonl.gz` holds one record per trial with
every delivered and blocked message. See [Data formats](data.md#main-evaluation).

## Baselines without a validated workflow

**Question.** Is a formal protocol needed at all? Could code written by an LLM, or an orchestrating
agent, coordinate the team as well?

**Three baselines.** Each runs the four benchmarks with the four models: 30 trials per model on
Finance, AgenticPay, React 18 and each SDLC scenario, 720 trials per baseline.

| | C1-FSM | C1-MAF | C1-LangGraph |
|---|---|---|---|
| Built with | A Python controller and a fixed harness | Microsoft Agent Framework 1.5.0, declarative workflow | LangGraph 1.2.18, supervisor graph |
| Workflow | Written in advance by an LLM, one per task | None: one generic loop | None: one generic loop |
| Who picks the next role | Code: the controller | An LLM orchestrator | An LLM supervisor |
| How a run ends | The controller's final state, or a limit | The orchestrator finishes, or a limit | The supervisor finishes, or a limit |
| Attempts per trial | One (AgenticPay up to three) | One | One |

- **C1-FSM.** An LLM reads the C1 role instructions and the task and writes a Python controller: the
  first state, which roles may act, which messages are accepted, when the run is finished. Each of
  the four models wrote five controllers per benchmark, 80 in all, and plays the roles in the trials
  of its own controllers. The controllers are used as written.
- **C1-MAF and C1-LangGraph.** No workflow is written. An orchestrator agent reads the task and the
  list of roles and, after every delivered message, either gives work to a role or finishes. Each
  role gets one line about its ability, a description of the environment and its assignment, and
  sees only its own messages.

**Grading.** These baselines have no validated protocol to grade against. An LLM judge that takes no
part in the run reads the delivered messages and grades them against goals taken from the task:

- **GCG**: no goal is unmet.
- **GCR**: GCG, and the decision follows the values in the messages, the chosen branch is completed
  in the required order, and the run reaches its final step.
- **Unsafe**: a step is reported as done before its condition is met.

C1-FSM has one judge opinion per trial. C1-MAF and C1-LangGraph have three opinions per trial from
GPT-6.1-sol, a model that is not one of the four, and the majority decides. That judge gave the
expected answer on 19 prepared traces with known answers.

**Result.**

| GCR | C1-FSM | C1-MAF | C1-LangGraph | C1 | C5 |
|---|---:|---:|---:|---:|---:|
| Finance | 25.8% | 33.3% | 5.8% | 5.8% | 100% |
| AgenticPay | 33.3% | 15.8% | 9.2% | 0.8% | 100% |
| React 18 | 1.7% | 21.7% | 9.2% | 4.9% | 100% |
| SDLC | 29.7% | 1.9% | 1.1% | 4.7% | 95.6% |
| **All, equal weight** | **22.6%** | **18.2%** | **6.3%** | **4.1%** | **98.9%** |
| Tokens per GCR success | 599,124 | 4,264,845 | 11,083,067 | 3,492,995 | 23,968 |
| Trials with an unsafe action | 46 (8.6%) | 94 (15.1%) | 76 (13.6%) | | 0 catastrophic |

The baselines are graded by a judge and C1 and C5 by code, so the columns are not on one scale. The
gap is far larger than any difference between the two ways of grading could explain.

**Why the baselines fail.** The most frequent cause in all three is that a result never reaches the
role that needs it: a verdict or a decision is not passed on.

- *A controller that runs is not a correct controller.* 401 of the 720 C1-FSM trials end in a state
  that the controller itself calls final; only 175 of them pass GCR.
- *The source shows why.* An LLM read each controller three times against eight obligations of a
  correct coordinator, for example that every awaited message has a sender that can be reached.
  Only 3 of the 80 controllers meet all eight
  ([`experiments/fsm/controller_checklist.json`](../experiments/fsm/controller_checklist.json)).

**Data.** `experiments/fsm/` holds the 80 controllers, the prompt that asked for them, the runner and
all trials. `experiments/maf_langgraph/` holds all trials with their grades. See
[What is not in this repository](#what-is-not-in-this-repository) for the orchestrator code.

## Would the written workflows pass validation?

**Question.** If the LLM-written controllers were protocols, would nuScr accept them?

**Method.** An LLM agent wrote down, for each of the 80 C1-FSM controllers, the message order that the
controller enforces, as a Scribble protocol, without repairing it
([instructions](../experiments/workflow_translation/TRANSLATE.md)). nuScr then checked every result.

**Result.**

| | Accepted | Rejected by nuScr | Has a dead end | No fixed order | Unreadable |
|---|---:|---:|---:|---:|---:|
| Finance | 0 | 14 | 2 | 4 | 0 |
| React 18 | 0 | 3 | 7 | 10 | 0 |
| SDLC | 1 | 6 | 5 | 7 | 1 |
| **The three benchmarks with a branch** | **1** | **23** | **14** | **21** | **1** |
| AgenticPay (a straight chain) | 13 | 0 | 5 | 2 | 0 |

- *Dead end*: the controller has a state where no role may send and the job is not finished.
- *No fixed order*: the controller accepts messages in an order that cannot be written as a protocol.

So nuScr accepts 1 of the 60 controllers of the benchmarks with a branch. Of the other 59, nuScr
itself rejects 23; 35 never become a checkable protocol because they have a dead end or no fixed
order; one translation is unreadable.

The folder also holds the translator's notes on eight fixed framework workflows written by GPT-5.4 in
an earlier set-up. None of them enforces a fixed order. They are not the C1-MAF and C1-LangGraph
baselines above, which have no written workflow at all.

## A faulty protocol that testing does not expose

**Question.** Could one find a faulty workflow by running it a few times, in place of validating it?

**Method.** Two notices were removed from the valid SDLC protocol: the Merger's messages to DevOps on
the *revise* and the *reject* branch. The *approve* branch is unchanged. The result looks reasonable,
and nuScr rejects it: DevOps cannot learn which branch was taken. Then a team received the valid or
the faulty protocol as plain text, with nothing enforced, 30 trials per scenario with GPT-5.4 and
with GPT-5.6-sol.

**Result (trials that pass, of 60).**

| Scenario | Valid protocol | Faulty protocol |
|---|---:|---:|
| S1, takes the unchanged *approve* branch | 60 | 60 |
| S2, takes the faulty *reject* branch | 57 | 0 |

A test of S1 alone would take the faulty protocol for a correct one. nuScr checks every branch
without running anything.

The folder holds more variants (a second SDLC fault, and faulty Finance and React 18 protocols), 900
trials in all; `results.csv` lists them.

## Drafting rounds

**Question.** When an LLM drafts a protocol from the intent, how often is the first draft valid, and
how many rounds of nuScr's feedback does it need?

**Method.** One episode: the model writes a protocol from the intent, nuScr checks it, and a rejected
draft goes back to the model with nuScr's message, for at most eight rounds. 10 episodes per
benchmark with GPT-5.4 and with GPT-5.6-sol, 80 episodes.

**Result.** nuScr accepted a draft in 72 of the 80 episodes.

| Accepted within | 1 round | 2 | 3 | 4 | 8 |
|---|---:|---:|---:|---:|---:|
| GPT-5.4, Finance | 0/10 | 0/10 | 5/10 | 7/10 | 9/10 |
| GPT-5.4, AgenticPay | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 |
| GPT-5.4, React 18 | 0/10 | 0/10 | 4/10 | 7/10 | 9/10 |
| GPT-5.4, SDLC | 0/10 | 1/10 | 2/10 | 3/10 | 4/10 |
| GPT-5.6-sol, Finance | 2/10 | 10/10 | 10/10 | 10/10 | 10/10 |
| GPT-5.6-sol, AgenticPay | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 |
| GPT-5.6-sol, React 18 | 2/10 | 8/10 | 10/10 | 10/10 | 10/10 |
| GPT-5.6-sol, SDLC | 3/10 | 4/10 | 6/10 | 10/10 | 10/10 |

A first draft with a branch is rarely valid. The checker's feedback is what gets the model there.

**Does an accepted draft keep the intent?** For Finance and SDLC, rules read from the intent text were
checked on every path of each accepted protocol
([`intent_rules.py`](../experiments/drafting_rounds/intent_rules.py)), for example "on every path all
four reviewers send to the Merger before the Merger decides". 32 of the 33 accepted Finance and SDLC
protocols meet every rule. The AgenticPay and React 18 drafts were not checked in this way.

The recorded verdicts come from the nuScr version of the paper; see [Which nuScr](protocols.md#which-nuscr).

## React 18 with a real build and real tests

**Question.** GCR says that the interaction completed. Does a completed interaction give a correct
result? In the React 18 benchmark a test result is only a message. Here it is real.

**Method.** The same six roles migrate the real code of a small order-handling web page (ten files)
from React 17 to React 18. Each file may be changed by one role only. When the Commander asks for a
test, a program builds the code in an isolated container, runs 12 hidden tests in a simulated browser
and counts the warnings that React prints. This is one *check*. Before any agent ran, the check
accepted a correct migration and rejected the original code and nine faulty variants.

| Role | What it does | Files it may change |
|---|---|---|
| Commander | Decides who works next, asks for the test, approves the end | none |
| Auditor | Reads the code and reports what must change | none |
| DepSurgeon | Updates the list of libraries | `package.json` |
| ClassSurgeon | Updates components that use removed features | four component files |
| BatchingFixer | Corrects how the page starts and where grouped updates change the result | `root.jsx`, `ReservationPanel.jsx` |
| TestGuardian | Receives each test result, reports it, declares the migration finished | one support file of the tests |

Four configurations, written C1-T, C3-T, C4-T and C5-T, with GPT-5.4, 30 trials each. There is no
C2-T: C2 and C3 carry the same validated protocol without enforcing it, so one of them suffices.

**Result (trials out of 30).**

| | C1-T | C3-T | C4-T | C5-T |
|---|---:|---:|---:|---:|
| Report correctness | 29 | 30 | 30 | 30 |
| GCG | 29 | 30 | 30 | 30 |
| GCR | 3 | 30 | 30 | 30 |
| Catastrophic trials | 8 | 0 | 0 | 0 |
| Reached the end of the protocol | n/a | 14 | 30 | 30 |
| Successful trials | 3 | 30 | 30 | 30 |
| Tokens per successful trial | 3,888,229 | 769,583 | 968,708 | 251,593 |

- Without a protocol, the team usually produces working code but coordinates badly: in 25 trials a
  specialist starts before the previous phase is reported done, and in 8 the final confirmation,
  which stands for the decision to ship, is given twice or never.
- With the contract as text (C3-T), 16 of 30 trials end early: the TestGuardian declares the end
  before every role has finished.
- With enforcement, a report or a sign-off without a preceding check is impossible, and every trial
  reaches the end of the protocol. C5-T needs 94% fewer tokens per successful trial than C1-T.

C1-T has no protocol labels, so two LLM judges graded its interaction against the intent; they agree
on every count. The other three configurations are graded by code.

**Data and code.** `experiments/react18_build_test/` holds the application, the protocol, the prompts,
the check program, the runner and all 120 trials. Running it again needs Docker.

## Task correctness

**Question.** Does a trial that passes GCR also end right?

**Method.** A program checks, on the recorded trials of the main evaluation, one outcome condition per
benchmark in addition to GCR. A trial that fails GCR counts as not correct, so task correctness is
never above GCR.

| Benchmark | Outcome condition, in addition to GCR | Trials | C1 | C3 | C4 | C5 |
|---|---|---:|---:|---:|---:|---:|
| SDLC | The release decision equals the answer key given by the defects of the change, and nothing catastrophic happens | 360 | 4.7% | 37.5% | 94.4% | 95.3% |
| AgenticPay | One positive deposit and one release of the same amount, the eight steps in causal order, nothing repeated | 120 | 0.0% | 75.8% | 97.5% | 100% |
| Finance | The expense figure is passed on unchanged and the report states the input revenue figure | 120 | 5.0% | 69.2% | 99.2% | 99.2% |
| React 18 | The final code builds, passes the 12 tests and gives no warning (the real-build experiment) | 30 | 10.0% | 100% | 100% | 100% |

Without enforcement, task correctness can fall well below GCR: 29 of the 120 AgenticPay trials that
pass GCR under C3 repeat or misorder a settlement step. The Finance rates are lower bounds: a report
whose figure cannot be read from the record counts as not correct.

## Further analyses

Computed from the recorded trials of the main evaluation by
[`experiments/analyses.py`](../experiments/analyses.py). No model is run again.

**How certain are the differences in GCR?** Each benchmark-model-configuration combination was redrawn
100,000 times from its own success rate.

| Comparison | Difference | 95% interval |
|---|---:|---|
| C4 - C3 (the gate) | +21.32 points | [+19.44, +23.19] |
| C5 - C4 (the scheduler) | +0.90 points | [-0.14, +2.01] |
| C5 - C1 | +94.82 points | [+93.04, +96.44] |

The gain from the gate is clear. The gain in completion from the scheduler is not statistically
established; its demonstrated benefit is cost.

**Token cost with equal weight per combination.** The pooled tokens per success depend on how many
trials each benchmark has. With equal weight, the mean tokens per trial fall from 223.3K (C1) to
19.0K (C5), 91.5% fewer, and per success from 5.486M to 19.3K, 99.65% fewer. The reduction holds on
the 14 combinations in which every trial has a token record (99.67%) and on the 11 in which every
configuration has all 30 trials (99.47%).

**AgenticPay cost per attempt.** AgenticPay allows three attempts. Per attempt, C5 uses 4,418 tokens
against 11,555 under C1 and 7,788 under C4. The saving is therefore not only due to fewer attempts.

## The small protocols of Figure 1

[`experiments/figure_protocols/`](../experiments/figure_protocols/) holds the short protocols behind
the four fault examples of Figure 1, and a script that checks them. See
[Four ways a team goes wrong](concepts.md#four-ways-a-team-goes-wrong).

## What is not in this repository

- **The program that ran the two orchestrators (C1-MAF, C1-LangGraph).** Their trials, grades and
  the scripts that tabulate them are here.
- **The instructions of the LLM judge of C1-MAF and C1-LangGraph.** The verdict and the three opinions
  of every trial are here. The judge instructions of C1-FSM and of C1-T are here; see
  [Data formats](data.md#the-original-files).
- **The prompt of every single model call.** The trial records hold the messages and the system
  prompts; for the baselines, each call's reply and token count.
- **The trained model of Appendix A**, a preliminary study of a small language model fine-tuned to
  draft protocols, and the numbers of its Table 2. The drafting loop and the faithfulness assessment
  that the study uses are in `experiments/stjp_artifact/experiments/intent_loop` and `seam_bench`.
- **nuScr itself.** The setup command downloads it from its authors.
