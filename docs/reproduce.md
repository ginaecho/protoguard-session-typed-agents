# Reproduce the paper

Each table, figure and number of the paper next to the command that rebuilds it from the recorded
trials. No command on this page calls a model. Run them from the top folder of the repository.

## Contents

- [Before you start](#before-you-start)
- [Everything in five commands](#everything-in-five-commands)
- [Section 5: the headline numbers](#section-5-the-headline-numbers)
- [Tables 4 to 9: the main evaluation](#tables-4-to-9-the-main-evaluation)
- [Tables 12 to 15 and Figures 7 and 8: the baselines](#tables-12-to-15-and-figures-7-and-8-the-baselines)
- [Appendix H: statements about the baselines](#appendix-h-statements-about-the-baselines)
- [Table 17 and Figure 9: React 18 with a real build](#table-17-and-figure-9-react-18-with-a-real-build)
- [Table 18: task correctness](#table-18-task-correctness)
- [Table 19 and the cost analyses](#table-19-and-the-cost-analyses)
- [Figure 1 and Table 3: the small fault examples](#figure-1-and-table-3-the-small-fault-examples)
- [Appendix B: the SDLC protocol](#appendix-b-the-sdlc-protocol)
- [Replay: do the recorded trials follow the contracts?](#replay-do-the-recorded-trials-follow-the-contracts)
- [Tables that describe, not measure](#tables-that-describe-not-measure)
- [Differences from the printed paper](#differences-from-the-printed-paper)
- [Run the experiments again with a model](#run-the-experiments-again-with-a-model)

## Before you start

| You need | For |
|---|---|
| Python 3.11 or later | everything |
| `pip install numpy` | `experiments/analyses.py` only |
| Node.js 18 or later and nuScr ([how to install](protocols.md#which-nuscr)) | the commands marked "needs nuScr" |

## Everything in five commands

```bash
python experiments/tables.py
```

```bash
python experiments/analyses.py
```

```bash
python experiments/react18_build_test/table.py
```

```bash
python experiments/task_correctness/outcome_checks.py
```

```bash
python -m pytest tests
```

The last command also checks the headline numbers against the recorded trials.

## Section 5: the headline numbers

```bash
python experiments/tables.py summary
```

| In the paper | Printed by the command |
|---|---|
| Macro-averaged GCG 5.5%, 88.3%, 83.3%, 98.0%, 99.0% for C1 to C5 | column `GCG %` |
| Macro-averaged GCR 4.1%, 82.6%, 76.7%, 98.0%, 98.9% | column `GCR %` |
| Catastrophic-trial rates 50.7%, 1.7%, 1.5%, 0.2%, 0% | column `Catastrophic %` |
| Mean of the 16 median times: 249.6 s (C1), 145.6 s (C4), 47.6 s (C5) | column `Median seconds`: 249.6, 145.6, **47.5** |
| Pooled tokens per success from 3.49M (C1) to 24.0K (C5) | column `Tokens/success (pooled)`: 3,492,995 and 23,968 |
| Mean tokens per success about 66.3% lower under C5 than C4 | the line below the table: **66.2%** |

Figures 5 and 6 plot these numbers per benchmark and model; the next section prints them.

## Tables 4 to 9: the main evaluation

| Table | Content | Command |
|---|---|---|
| 4 | SDLC: GCR, CAT, delivered, blocked, tokens and dollars per success | `python experiments/tables.py sdlc` |
| 5 | SDLC by model | same command |
| 6 | SDLC by scenario: GCG, GCR, CAT | same command |
| 7 | Finance | `python experiments/tables.py finance` |
| 8 | AgenticPay, with the first-attempt grade and the catastrophes | `python experiments/tables.py agenticpay` |
| 9 | React 18 by model, with the catastrophes | `python experiments/tables.py react18` |

What each column is computed from:

| Column | Source |
|---|---|
| GCR of SDLC | `main_evaluation/sdlc_gcr.csv`, one grade per trial from the original grading |
| GCG of SDLC (Table 6) | `main_evaluation/sdlc_gcg_cells.csv`, the counts per scenario, model and configuration from the original grading. Its GCR counts are checked against the per-trial file on every run |
| GCG, GCR, CAT, Clean of Finance | the `grading` entry of every trial record |
| GCR of AgenticPay and React 18 | `goal_succeeded` of every trial record |
| CAT of SDLC | `scenario_grade.catastrophe` of every trial record |
| CAT of AgenticPay, first-attempt grade | recomputed from `attempt_log`, the messages of every attempt |
| CAT of React 18 | recomputed from the delivered messages |
| Delivered, Blocked | counted from the recorded messages |
| Tokens, seconds | `usage` and `seconds` of every trial record |
| Dollars | tokens times the rates in `experiments/model_prices.json` |

## Tables 12 to 15 and Figures 7 and 8: the baselines

```bash
python experiments/tables.py baselines
```

| In the paper | Printed as |
|---|---|
| Table 12: GCR per benchmark; 22.6%, 18.2%, 6.3% overall | Table 12 |
| Table 13: tokens per GCR success; 599,124, 4,264,845, 11,083,067 | Table 13 |
| Table 14: GCG, GCR and unsafe rate by model | Table 14 |
| Table 15: one cause for every trial that did not pass | Table 15 |
| Figures 7 and 8: 46, 94 and 76 trials with an unsafe action (8.6%, 15.1%, 13.6%); median times | the last table |

The grades come from the LLM judges and are stored per trial in `fsm/trials.csv` and
`maf_langgraph/trials.csv`.

## Appendix H: statements about the baselines

| Statement | Command | Output |
|---|---|---|
| Of the 401 C1-FSM trials that end in a state the controller declares final, 175 pass GCR | `python experiments/tables.py baselines` | last line |
| 3 of the 80 controllers meet eight obligations of a correct coordinator | `python experiments/fsm/run.py reviews` | last line |
| All 80 controllers load and run; the recorded messages are accepted again | `python experiments/fsm/run.py replay` | 720 of 720 |
| nuScr accepts 1 of the 60 protocols derived from the controllers of the benchmarks with a branch | `python experiments/workflow_translation/check.py` (needs nuScr) | row "with a branch": 1 accepted |
| nuScr rejects the SDLC protocol without the two notices to DevOps | `python experiments/defective_protocols/run.py check` (needs nuScr) | `sdlc_bad_devops_not_told  REJECTED` |
| S1: 60 of 60 pass with either protocol. S2: 57 of 60 with the valid one, 0 with the faulty one | `python experiments/defective_protocols/run.py table` | columns "valid protocol" and "DevOps not told" |
| An LLM reaches a valid protocol with nuScr's feedback (72 of 80 episodes) | `python experiments/drafting_rounds/draft.py table` | last line |

## Table 17 and Figure 9: React 18 with a real build

```bash
python experiments/react18_build_test/table.py
```

Prints every row of Table 17. Code correctness, report correctness and the tokens are computed from
the recorded checks and messages. GCG, GCR and the catastrophes of C3-T to C5-T are computed by code;
those of C1-T come from the two LLM judges in `c1_judges.json`.

## Table 18: task correctness

```bash
python experiments/task_correctness/outcome_checks.py
```

The rows named "task correctness" (SDLC), "GCR and settlement-trace check" (AgenticPay) and "GCR and
expense unchanged and report figure" (Finance) are the three first rows of Table 18. The React 18 row
is the "Successful trials" row of Table 17.

## Table 19 and the cost analyses

```bash
python experiments/analyses.py
```

| In the paper (Appendix J) | Printed as |
|---|---|
| Table 19: +21.32 [+19.44, +23.19], +0.90 [-0.14, +2.01], +94.82 [+93.04, +96.44] points | first table |
| Equal weights: 5.486M to 19.3K tokens per success (99.65%), 223.3K to 19.0K per trial (91.5%) | row "all 16 combinations" |
| 99.67% on 14 combinations [99.37%, 99.85%]; 99.47% on 11 [98.96%, 99.77%] | the next two rows |
| AgenticPay: 11,555, 7,788 and 4,418 tokens per attempt; 61.8% and 43.3% fewer | last table |

The script uses a fixed random seed, so the intervals come out the same on every run.

## Figure 1 and Table 3: the small fault examples

```bash
python experiments/figure_protocols/check.py
```

Needs nuScr. It checks the protocols of the examples and the circular wait of panel (d).

## Appendix B: the SDLC protocol

The protocol is [`benchmarks/sdlc/protocol.scr`](../benchmarks/sdlc/protocol.scr). The Merger's
contract in `benchmarks/sdlc/contracts.json` has 25 states and 26 transitions, as the paper says.
`python -m protoguard check sdlc` (needs nuScr) validates the protocol and confirms that nuScr projects
the same contracts.

## Replay: do the recorded trials follow the contracts?

```bash
python -m protoguard replay
```

Every recorded trial of C2 to C5 is sent through the monitors again.

| | C2 | C3 | C4 | C5 |
|---|---:|---:|---:|---:|
| SDLC: trials that follow the protocol | 108 of 359 | 84 of 359 | 358 of 358 | 360 of 360 |
| Finance | 46 of 120 | 47 of 120 | 120 of 120 | 120 of 120 |
| AgenticPay | 116 of 120 | 85 of 120 | 120 of 120 | 120 of 120 |
| React 18 | 104 of 120 | 110 of 120 | 113 of 115 | 120 of 120 |

This shows that enforcement, not grading, separates the configurations. The React 18 trials ran on a
hosted agent service. Two of its 115 C4 trials contain a repeated `DepsFixed` message that this
monitor does not accept; the service recorded no violation for them.

## Tables that describe, not measure

| Table | Content | Where it is documented |
|---|---|---|
| 1 | The four benchmarks and what each stresses | [Benchmarks](benchmarks.md#overview) |
| 10 | What the C1 prompts contain | [Benchmarks](benchmarks.md#what-the-roles-read-without-a-protocol-c1) |
| 11 | The three baselines side by side | [Experiments](experiments.md#baselines-without-a-validated-workflow) |
| 16 | Roles and files of the real-build experiment | [Experiments](experiments.md#react-18-with-a-real-build-and-real-tests) |
| 2 | A preliminary study of a small drafting model (Appendix A) | [not in this repository](experiments.md#what-is-not-in-this-repository) |

## Differences from the printed paper

Every other number printed by the commands above equals the paper's.

| Where | Paper | Recorded trials | Reason |
|---|---|---|---|
| Table 4, delivered violations of C2 | 3,536 | 3,535 | Not established; the recorded messages give one fewer |
| Table 7, tokens per trial of C1 | 89,291 | 89,292 | Rounding of 89,291.5 |
| Section 5, median time of C5 | 47.6 s | 47.5 s | Rounding of the per-combination medians. The reductions of 80.9% and 67.3% become 81.0% and 67.3% |
| Section 5, tokens per success, C4 to C5 | about 66.3% | 66.2% | Rounding |
| Section 5.4, "nuScr rejects 59 of 60" | 59 rejected | 1 accepted, 23 rejected by nuScr, 35 with a dead end or no fixed order, 1 unreadable | The appendix states it exactly: nuScr accepts 1 of 60. The other 59 are not all nuScr rejections |
| Validation of React 18 and of one Figure 1 protocol | accepted by nuScr | rejected by the official nuScr build | The paper used a research version of nuScr; see [Which nuScr](protocols.md#which-nuscr) |

## Run the experiments again with a model

These commands call a model and cost tokens. The [main README](../README.md#run-the-benchmarks-with-a-model)
explains the settings. New runs will not give exactly the recorded numbers: models answer differently
each time.

| Experiment | Command |
|---|---|
| Main evaluation | `python -m protoguard run finance --config C1 C2 C3 C4 C5 --model gpt-5.4 --trials 30` |
| C1-FSM, one trial | `python experiments/fsm/run.py run --benchmark finance --model gpt-5.4 --controller experiments/fsm/controllers/gpt-5.4/finance/ep01.py` |
| C1-FSM, a new controller | `python experiments/fsm/run.py write --benchmark finance --model gpt-5.4 --out my_controller.py` |
| React 18 with a real build (needs Docker) | `python experiments/react18_build_test/check.py --build-image`, then `python experiments/react18_build_test/run.py --config C5-T --model gpt-5.4` |
| A faulty protocol as text | `python experiments/defective_protocols/run.py run --protocol sdlc_bad_devops_not_told --scenario S2 --model gpt-5.4` |
| Drafting rounds | `python experiments/drafting_rounds/draft.py run --benchmark finance --model gpt-5.4` |

A new run of C1 on SDLC is graded by the pair of roles only, which is stricter than the grading of the
recorded C1 trials.
