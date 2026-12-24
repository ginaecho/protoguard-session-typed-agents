# Experiments

The recorded trials of every experiment of the paper, and the scripts that rebuild the results from
them. Every experiment here is on the four benchmarks of the paper and on nothing else: the **SDLC
release gate**, the **Finance report**, the **AgenticPay settlement** and the **React 18 migration**.

Run every command from the top folder of the repository. None of the commands in the table
"Rebuild the results" calls a model.

## Contents

- [The four use cases](#the-four-use-cases)
- [What was measured on them](#what-was-measured-on-them)
- [Rebuild the results](#rebuild-the-results)
- [Look at a trial](#look-at-a-trial)
- [Run an experiment again](#run-an-experiment-again)
- [More](#more)

## The four use cases

Everything in this folder is about these four use cases of the paper, and no other:

| Use case | Team definition |
|---|---|
| SDLC release gate | [`benchmarks/sdlc`](../benchmarks/sdlc/) |
| Finance report | [`benchmarks/finance`](../benchmarks/finance/) |
| AgenticPay settlement | [`benchmarks/agenticpay`](../benchmarks/agenticpay/) |
| React 18 migration | [`benchmarks/react18`](../benchmarks/react18/) |

## What was measured on them

The paper runs the same four use cases in several ways. Each folder holds the recorded trials of one of
them. A tick shows which use cases a folder covers.

| Folder | What the paper measures | In the paper | SDLC | Finance | AgenticPay | React 18 | Recorded trials |
|---|---|---|:-:|:-:|:-:|:-:|---:|
| [`main_evaluation`](main_evaluation/) | The five configurations C1 to C5 | Section 5, Appendices D to F | ✓ | ✓ | ✓ | ✓ | 3,566 |
| [`fsm`](fsm/) | Baseline C1-FSM: a state machine written by an LLM | Section 5.4, Appendix H | ✓ | ✓ | ✓ | ✓ | 720 |
| [`maf_langgraph`](maf_langgraph/) | Baselines C1-MAF and C1-LangGraph: an LLM orchestrator | Section 5.4, Appendix H | ✓ | ✓ | ✓ | ✓ | 1,440 |
| [`workflow_translation`](workflow_translation/) | Would the C1-FSM state machines pass validation? | Appendix H | ✓ | ✓ | ✓ | ✓ | 88 workflows |
| [`defective_protocols`](defective_protocols/) | A faulty protocol that a test of one scenario does not expose | Appendix H | ✓ | ✓ | ✓ | ✓ | 900 |
| [`react18_build_test`](react18_build_test/) | The same team on real code, with a real build and real tests | Appendix I | | | | ✓ | 120 |
| [`task_correctness`](task_correctness/) | Did a successful trial also end right? | Appendix J | ✓ | ✓ | ✓ | ✓ | uses `main_evaluation` |
| [`analyses.py`](analyses.py) | Uncertainty, cost with equal weights, cost per attempt | Appendix J | ✓ | ✓ | ✓ | ✓ | uses `main_evaluation` |
| [`figure_protocols`](figure_protocols/) | The small fault examples of Figure 1, cut from the four use cases | Figure 1, Appendix C | ✓ | ✓ | ✓ | ✓ | none |
| [`drafting_rounds`](drafting_rounds/) | Rounds of nuScr feedback until an LLM's draft of each use case's protocol is valid | not in the paper; supports Section 4.1 | ✓ | ✓ | ✓ | ✓ | 80 episodes |
| [`stjp_artifact`](stjp_artifact/) | The artifact submitted with the paper | Reproducibility Statement | ✓ | ✓ | ✓ | ✓ | the first release of the `main_evaluation` records |

Six experiment folders also have a file `original_run_files.jsonl.gz` in their `traces` folder, where
their runs wrote more files than the trials themselves: summaries, manifests, and the packets and opinions of
the LLM judges.

[docs/experiments.md](../docs/experiments.md) describes each one: the question, the method and the result.

## Rebuild the results

| Result in the paper | Command |
|---|---|
| Section 5 headline numbers; Tables 4 to 9; Tables 12 to 15 | `python experiments/tables.py` |
| Table 19, cost with equal weights, cost per attempt (needs numpy) | `python experiments/analyses.py` |
| Table 17, React 18 with a real build | `python experiments/react18_build_test/table.py` |
| Table 18, task correctness | `python experiments/task_correctness/outcome_checks.py` |
| Source reviews of the 80 controllers | `python experiments/fsm/run.py reviews` |
| A faulty protocol that a test of one scenario does not expose | `python experiments/defective_protocols/run.py table` |
| Drafting rounds | `python experiments/drafting_rounds/draft.py table` |
| Do the recorded trials follow the contracts? | `python -m protoguard replay` |
| Do the 80 controllers accept their recorded messages again? | `python experiments/fsm/run.py replay` |
| Controllers as protocols (needs nuScr) | `python experiments/workflow_translation/check.py` |
| The faulty protocols, checked (needs nuScr) | `python experiments/defective_protocols/run.py check` |
| The Figure 1 protocols, checked (needs nuScr) | `python experiments/figure_protocols/check.py` |

[docs/reproduce.md](../docs/reproduce.md) lists every number of the paper next to what these commands
print, and the few places where they differ.

## Look at a trial

Trials are stored in the `traces` folder of each experiment as `*.jsonl.gz` files, one trial per line. List them, print one, or unpack all as
files:

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz
```

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz --show gpt-5.4/ep01/standard-r00
```

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz --unpack results/unpacked
```

[docs/data.md](../docs/data.md) describes the content of every file.

## Run an experiment again

These commands call a model. The [main README](../README.md#run-the-benchmarks-with-a-model) explains
the settings.

| Experiment | Command |
|---|---|
| Main evaluation | `python -m protoguard run finance --config C1 C2 C3 C4 C5 --model gpt-5.4 --trials 30` |
| C1-FSM | `python experiments/fsm/run.py run --benchmark finance --model gpt-5.4 --controller experiments/fsm/controllers/gpt-5.4/finance/ep01.py` |
| React 18 with a real build (needs Docker) | `python experiments/react18_build_test/check.py --build-image`, then `python experiments/react18_build_test/run.py --config C5-T --model gpt-5.4` |
| A faulty protocol as text | `python experiments/defective_protocols/run.py run --protocol sdlc_bad_devops_not_told --scenario S2 --model gpt-5.4` |
| Drafting rounds | `python experiments/drafting_rounds/draft.py run --benchmark finance --model gpt-5.4` |

## More

- `stjp_artifact/` is the artifact as it was submitted with the paper. It holds the static tool chain
  (`stjp_artifact/stjp_core`), the drafting and faithfulness pipeline (`stjp_artifact/experiments/intent_loop`,
  `stjp_artifact/experiments/seam_bench`), the definitions of the four benchmarks
  (`stjp_artifact/experiments/cases`), the trial records as first released (`stjp_artifact/evidence`), and its
  own table and replay scripts (`stjp_artifact/analysis`, `stjp_artifact/reference_runtime`). Its other test cases
  were removed, so the tests of its pipeline that used them no longer run. Its README was written for the
  anonymous submission and says that the runtime is withheld; the runtime is now in
  [`protoguard/`](../protoguard/). To rebuild the paper's numbers, use the commands above.

- C1-MAF and C1-LangGraph are provided as recorded trials with their grades. The program that ran the two orchestrators is not included.
- The grades of the baselines come from LLM judges. Each trial holds its `grade.json`.
- [What is not in this repository](../docs/experiments.md#what-is-not-in-this-repository).
