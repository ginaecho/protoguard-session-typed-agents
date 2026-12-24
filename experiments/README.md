# Experiments

Run every command from the top folder of the repository. All of them work offline, without an API key.

| Folder | Experiment | Recorded trials | Rebuild the result |
|---|---|---:|---|
| `main_evaluation` | C1 to C5 on four benchmarks and four models (Tables 4 to 9) | 3,566 | `python experiments/tables.py sdlc finance agenticpay react18` |
| `fsm` | C1-FSM, a state machine written by an LLM (Tables 12 to 15) | 720 | `python experiments/tables.py baselines` |
| `maf_langgraph` | C1-MAF and C1-LangGraph, an LLM orchestrator (Tables 12 to 15) | 1,440 | `python experiments/tables.py baselines` |
| `react18_build_test` | React 18 with a real build and real tests (Table 17) | 120 | `python experiments/react18_build_test/table.py` |
| `task_correctness` | Did a completed trial also end right? (Table 18) | uses `main_evaluation` | `python experiments/task_correctness/outcome_checks.py` |
| `defective_protocols` | Protocols with a planted fault, given to a team as text | 900 | `python experiments/defective_protocols/run.py table` |
| `drafting_rounds` | How many rounds of nuScr feedback a drafting LLM needs | 80 | `python experiments/drafting_rounds/draft.py table` |
| `workflow_translation` | Would the 80 C1-FSM controllers pass static validation? | 80 controllers | `python experiments/workflow_translation/check.py` (needs nuScr) |

## Look at a trial

Trials are stored in `traces/*.jsonl.gz`, one trial per line. List them, print one, or unpack all as files:

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz
```

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz --show gpt-5.4/ep01/standard-r00
```

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz --unpack results/unpacked
```

Replay the trials of C2 to C5 through the contracts. Every C4 and C5 trial of SDLC, Finance and
AgenticPay follows them:

```bash
python -m protoguard replay
```

## Run an experiment again

These commands call a model. The [main README](../README.md#run-the-benchmarks-with-a-model) explains the settings.

| Experiment | Command |
|---|---|
| Main evaluation | `python -m protoguard run finance --config C1 C2 C3 C4 C5 --model gpt-5.4 --trials 30` |
| C1-FSM | `python experiments/fsm/run.py run --benchmark finance --model gpt-5.4 --controller experiments/fsm/controllers/gpt-5.4/finance/ep01.py` |
| React 18 with a real build (needs Docker) | `python experiments/react18_build_test/check.py --build-image`, then `python experiments/react18_build_test/run.py --config C5-T --model gpt-5.4` |
| Defective protocols | `python experiments/defective_protocols/run.py run --protocol sdlc_bad_devops_not_told --scenario S2 --model gpt-5.4` |
| Drafting rounds | `python experiments/drafting_rounds/draft.py run --benchmark finance --model gpt-5.4` |

`python experiments/fsm/run.py replay` sends all recorded C1-FSM messages through the 80 controllers again.

## Notes on the data

- **Main evaluation.** The records hold every delivered message and every blocked proposal. A
  payload is stored as its SHA-256 and its first 400 characters. The success grade (GCR) of the SDLC
  trials is in `main_evaluation/sdlc_gcr.csv`.
- **Left out of the rebuilt tables.** The catastrophe counts of AgenticPay and React 18, and the first-attempt
  column of AgenticPay, need the full payloads.
- **Rounding.** Two values differ by 1 from the printed ones: delivered messages of C2 on SDLC, and
  tokens per trial of C1 on Finance.
- **The runner.** SDLC, Finance and AgenticPay ran in cloud-hosted containers and React 18 through an agent service.
  `protoguard/runtime.py` holds the same loop for any chat model. A new run on SDLC grades C1 by
  the pair of roles only, which is stricter than the grading of the recorded C1 trials.
- **C1-MAF and C1-LangGraph** are provided as recorded trials, not as code.
- **Baseline grades** come from LLM judges. Each trial holds its `grade.json`.
- **Machine paths** inside recorded error texts were shortened.
