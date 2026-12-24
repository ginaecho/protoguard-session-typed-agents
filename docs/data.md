# Data formats

What is inside the recorded trial files, so that you can read them with your own code. Terms are
explained in the [Glossary](glossary.md).

## Contents

- [Trace files](#trace-files)
- [Look at a trial](#look-at-a-trial)
- [Main evaluation](#main-evaluation)
- [C1-FSM](#c1-fsm)
- [C1-MAF and C1-LangGraph](#c1-maf-and-c1-langgraph)
- [React 18 with a real build](#react-18-with-a-real-build)
- [Protocols with a planted fault](#protocols-with-a-planted-fault)
- [Drafting rounds](#drafting-rounds)
- [Workflow translation](#workflow-translation)
- [The original files](#the-original-files)
- [The grade files](#the-grade-files)
- [What was removed](#what-was-removed)

## Trace files

Trials are stored in files named `*.jsonl.gz`: a gzip file with one JSON object per line, one line
per trial. There are two layouts.

| Layout | Used by | A line is |
|---|---|---|
| **Record** | `main_evaluation` | One object with the fields of the trial |
| **File bundle** | all other experiments | `{"id": "...", "files": {"<name>": "<content>", ...}}`: the files that the experiment wrote for this trial, unchanged |

## Look at a trial

List the trials of a file, print one, or unpack all of them as ordinary files:

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz
```

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz --show gpt-5.4/ep01/standard-r00
```

```bash
python -m protoguard traces experiments/fsm/traces/finance.jsonl.gz --unpack results/unpacked
```

In Python:

```python
import gzip, json
with gzip.open("experiments/main_evaluation/traces/finance.jsonl.gz", "rt", encoding="utf-8") as file:
    trials = [json.loads(line) for line in file]
```

## Main evaluation

`experiments/main_evaluation/traces/{sdlc,finance,agenticpay,react18}.jsonl.gz`: 1,800, 600, 600 and
566 trials.

| Field | Content |
|---|---|
| `source` | The identifier of the trial. It also names the scenario, model, configuration and trial number |
| `model`, `model_key` | The model: `gpt54`, `mini`, `v4pro` or `v4flash` |
| `arm` | The configuration: `skills` (C1), `globalvalid` (C2), `localvalid` (C3), `localvalid_gate` (C4), `localvalid_sched` (C5) |
| `scenario` | SDLC only: `S1`, `S2` or `S4` |
| `trial` | The number of the trial within its cell |
| `attempts` | How many attempts the trial took |
| `status` | `valid`, or absent or `invalid` for the five SDLC trials without a result |
| `goal_succeeded`, `goal_grade` | The goal grade stored by the run: how many active goals passed |
| `terminated_by` | Why the last attempt stopped |
| `events` | Every delivered message of the last attempt: `step`, `sender`, `receiver`, `label`, `gate_verdict` and `payload` |
| `blocked_attempts`, `n_blocked_attempts` | The proposals that the gate refused |
| `violations` | The delivered messages that break the protocol, as seen by the monitor |
| `usage` | `prompt_tokens`, `completion_tokens`, `cached_tokens`, `total_tokens` and `calls`, over all attempts |
| `seconds` | Wall-clock time of the trial |
| `attempt_log` | AgenticPay only: for every attempt, how it `ended`, whether `all_goals_pass`, its `tokens`, and its `messages` as `[sender, receiver, label, breaks the protocol (1 or 0)]` |
| `grading` | Finance only: the grades of the trial (`gcg`, `gcr`, `cat`, `uniform_monitor_clean` and more) |
| `scenario_grade` | SDLC only: whether the outcome matches the scenario's answer key, and `catastrophe` |
| `artifact_rounds`, `artifact_deliveries` | SDLC only: which version of the change each reviewer was shown |

**Payloads are shortened.** A `payload` is `{"sha256": ..., "chars": ..., "preview": ...}`: the hash and
length of the full text and its first 400 characters.

Two more files in `experiments/main_evaluation/`:

| File | Content |
|---|---|
| `sdlc_gcr.csv` | `source, gcr`: the GCR grade of every SDLC trial |
| `sdlc_gcg_cells.csv` | `scenario, model, configuration, trials, gcg, gcr`: the GCG and GCR counts of every SDLC cell |

## C1-FSM

`experiments/fsm/traces/{finance,agenticpay,react18,sdlc}.jsonl.gz`: 720 trials. The `id` is
`<model>/<controller>/<scenario>-r<number>`.

| File in the bundle | Content |
|---|---|
| `result.json` | The trial: how it ended, every delivered message with its full payload, every rejection, calls and tokens |
| `attempt-NN/result.json`, `attempt-NN/events.jsonl` | The same for each attempt, and the harness events in order |
| `grade.json` | The judge's verdict: each goal's status with a reason, `gcg`, `gcr`, the `cause` of a failure |

Other files of the experiment:

| Path | Content |
|---|---|
| `controllers/<model>/<benchmark>/epNN.py` | The 80 controllers, as the models wrote them |
| `author_prompt.md`, `author_inputs/` | What the models were given to write a controller |
| `traces/controller_reviews.jsonl.gz` | For each controller, three readings of its source against the eight obligations in `controller_checklist.json` |
| `traces/superseded_token_limit.jsonl.gz` | 80 first runs that stopped on a token limit. They were run again without the limit and are not part of the results |
| `trials.csv` | One row per trial; see [The grade files](#the-grade-files) |

## C1-MAF and C1-LangGraph

`experiments/maf_langgraph/traces/{maf,langgraph}_{finance,agenticpay,react18,sdlc}.jsonl.gz`: 1,440
trials. The `id` is `<model>/<scenario>/<number>`; the scenario is `ordinary` outside SDLC.

| File in the bundle | Content |
|---|---|
| `result.json` | How the trial ended, tokens, calls, seconds, and every delivered message (`events`) with its full payload |
| `turns.jsonl` | One line per model call: the role called, its reply, the token usage, and the hash of its prompt |
| `grade.json` | The combined verdict (`GCG`, `GCR`, `unsafe_action_CAT`, the status of each goal) and the three opinions with their reasons |

## React 18 with a real build

`experiments/react18_build_test/traces/{C1-T,C3-T,C4-T,C5-T}.jsonl.gz`: 30 trials each.

| File in the bundle | Content |
|---|---|
| `result.json` | The trial: goals, delivered messages, tokens, and under `extra` every check and the final check |
| `deliveries.jsonl` | Every delivered message with the files it changed and the hash of the code at that moment |
| `proposals.jsonl` | Every reply of a role, with its tokens |
| `model_messages.jsonl` | The conversation of each role with its model |
| `checks/NNN/` | One check: the code that was tested (`input/`), `build.log`, `test.log`, and `evidence.json` with the result of the build, each test and the warnings |
| `final/` | The check of the final code after the trial ended |
| `final_files.json` | The final content of every file |

`c1_judges.json` holds the counts of the two LLM judges for C1-T, and the trials each judge failed.

## Protocols with a planted fault

`experiments/defective_protocols/traces/trials.jsonl.gz`: 900 trials. The `id` is
`<model>/<protocol>[_<scenario>]/trial-NNN`. Each bundle holds one `trial.json` with the delivered
`messages`, every `turn`, tokens, seconds and the `goals`. `results.csv` has one row per model and
protocol with the counts.

## Drafting rounds

`experiments/drafting_rounds/drafts/<model>/<benchmark>/<episode>/` holds plain files: `round-N.scr`,
the draft of each round, and `episode.json` with `valid_at_round` (the round in which nuScr accepted a
draft, or null) and the tokens.

## Workflow translation

`experiments/workflow_translation/translations/<workflow>/` holds `protocol.scr` (the message order of
the workflow as a protocol, absent when there is no fixed order), `protocol.normalized.scr` where a
rewrite into nuScr's form was needed, and `notes.json` with the translator's reasons. `results.csv`
has one row per workflow with its class and nuScr's message.

## The original files

Every experiment was first run and graded with its own scripts. They are kept unchanged:

| Path | Content |
|---|---|
| `experiments/<name>/original/approach/` | The scripts and inputs of the experiment as it was run: harness, grading scripts, judge rubrics, tests |
| `experiments/<name>/original/README.md`, `REPORT.md` | The experiment's own description and result tables |
| `experiments/<name>/traces/original_run_files.jsonl.gz` | Every other file the runs wrote: summaries, manifests, bindings, judge packets and opinions. One line per folder, in the file-bundle layout |
| `experiments/fsm/original/approach/capped_campaign/audit/rubric.json`, `CAT-spec.json` | What the judge of C1-FSM was told |
| `experiments/fsm/original/approach/grading/` | The grading contract, the judge's reviews (`review.zip`, `original.zip`) and the scripts that combine them |
| `experiments/react18_build_test/traces/original_run_files.jsonl.gz` | Includes `intent_judge/`: what the two judges of C1-T read (`packets`) and each of their three opinions per trial |
| `experiments/stjp_artifact/` | The artifact submitted with the paper: `stjp_core` (parser, validation, projection, guard checker), `experiments/intent_loop` and `seam_bench` (drafting, repair and the faithfulness assessment), `experiments/cases` (its test cases), `evidence` (the main-evaluation records as first released), `analysis` and `reference_runtime` (its own table and replay scripts) |

These files name folders as they were on the machine where they were written.

## The grade files

`experiments/fsm/trials.csv` and `experiments/maf_langgraph/trials.csv` have one row per trial:

| Column | Content |
|---|---|
| `configuration` | `C1-FSM`, `C1-MAF` or `C1-LangGraph` |
| `benchmark`, `model`, `scenario`, `trial` | Which trial |
| `gcg`, `gcr`, `unsafe` | `yes`, `no`, or `unknown` when the three opinions gave no majority. `unknown` counts as not passed and as not unsafe |
| `cause` | For a trial that did not pass GCR: `handoff` (a result did not reach the role that needs it), `step` (a step is missing), `order`, `unsafe`, `check` (a required check is missing), or another |
| `tokens`, `calls`, `seconds`, `delivered_messages` | Cost of the trial |
| `stopped` | How the trial ended |

## What was removed

- From the main evaluation: the prompts of each call, the raw model replies, logs, time stamps and the
  identifiers of the cloud resources. The system prompts of the roles are in `benchmarks/<name>/prompts/`.
- From the baselines: the prompt of each call (its hash is kept) and the network records.
- Machine paths inside recorded error texts were shortened.
