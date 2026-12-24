# Experiments

The recorded trials of every experiment of the paper, and the scripts that rebuild the results from
them. Every experiment here is on the four benchmarks of the paper and on nothing else: the **SDLC
release gate**, the **Finance report**, the **AgenticPay settlement** and the **React 18 migration**.

Run every command from the top folder of the repository. None of the commands in the table
"Rebuild the results" calls a model.

## Contents

- [What is here](#what-is-here)
- [Rebuild the results](#rebuild-the-results)
- [Look at a trial](#look-at-a-trial)
- [Run an experiment again](#run-an-experiment-again)
- [More](#more)

## What is here

| Folder | Experiment | Benchmarks | Recorded trials | In the paper |
|---|---|---|---:|---|
| [`main_evaluation`](main_evaluation/) | C1 to C5 with four models | SDLC, Finance, AgenticPay, React 18 | 3,566 | Section 5, Appendices D to F |
| [`fsm`](fsm/) | C1-FSM: a state machine written by an LLM, with the 80 controllers | SDLC, Finance, AgenticPay, React 18 | 720 | Section 5.4, Appendix H |
| [`maf_langgraph`](maf_langgraph/) | C1-MAF and C1-LangGraph: an LLM orchestrator | SDLC, Finance, AgenticPay, React 18 | 1,440 | Section 5.4, Appendix H |
| [`workflow_translation`](workflow_translation/) | The LLM-written workflows as protocols, checked by nuScr | SDLC, Finance, AgenticPay, React 18 | 88 workflows | Appendix H |
| [`defective_protocols`](defective_protocols/) | Protocols with a planted fault, given to a team as text | SDLC, Finance, AgenticPay, React 18 | 900 | Appendix H |
| [`react18_build_test`](react18_build_test/) | Real code with a real build and real tests | React 18 | 120 | Appendix I |
| [`task_correctness`](task_correctness/) | Did a successful trial also end right? | SDLC, Finance, AgenticPay (React 18 from `react18_build_test`) | uses `main_evaluation` | Appendix J |
| [`analyses.py`](analyses.py) | Uncertainty, cost with equal weights, cost per attempt | SDLC, Finance, AgenticPay, React 18 | uses `main_evaluation` | Appendix J |
| [`figure_protocols`](figure_protocols/) | The small protocols behind Figure 1, cut from the four benchmarks | SDLC, Finance, AgenticPay, React 18 | none | Figure 1, Appendix C |
| [`drafting_rounds`](drafting_rounds/) | Rounds of nuScr feedback until an LLM's draft of each benchmark protocol is valid | SDLC, Finance, AgenticPay, React 18 | 80 episodes | supports Section 4.1 |
| [`stjp_artifact`](stjp_artifact/) | The artifact submitted with the paper, reduced to the four benchmarks | SDLC, Finance, AgenticPay, React 18 | the main-evaluation records as first released | Reproducibility Statement |

Six experiment folders also have a file `original_run_files.jsonl.gz` in their `traces` folder, where its runs wrote more files than
the trials themselves: summaries, manifests, and the packets and opinions of the LLM judges.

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
