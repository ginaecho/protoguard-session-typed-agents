# Command reference

Every command and script of this repository. Run them from the top folder.

## Contents

- [Install](#install)
- [`python -m protoguard`](#python--m-protoguard)
  - [`demo`](#demo)
  - [`run`](#run)
  - [`check`](#check)
  - [`draft`](#draft)
  - [`compile`](#compile)
  - [`replay`](#replay)
  - [`traces`](#traces)
- [Model settings](#model-settings)
- [Experiment scripts](#experiment-scripts)
- [Tests](#tests)

## Install

| What you want to do | What you need |
|---|---|
| Rebuild the tables, replay trials, run the demo | Python 3.11 or later. Nothing to install |
| `experiments/analyses.py` | `pip install numpy` |
| Run a team with a model | `pip install -r requirements.txt` and the [model settings](#model-settings) |
| Validate or compile a protocol | Node.js 18 or later, and `node plugins/stjp-workflows/bin/stjp.js setup` once ([details](protocols.md#which-nuscr)) |
| The real-build experiment | Docker |
| The tests | `pip install pytest` |

## `python -m protoguard`

### `demo`

```bash
python -m protoguard demo
```

Runs one recorded SDLC team under C3, C4 and C5 and prints every delivered and blocked message. No
model, no key.

### `run`

```bash
python -m protoguard run <benchmark or folder> [--config C1 ... C5] [--model NAME] [--scenario S1|S2|S4] [--trials N] [--workers N] [--out FOLDER]
```

Runs a team. `<benchmark>` is `sdlc`, `finance`, `agenticpay`, `react18`, or the folder of your own
team.

| Option | Meaning | Default |
|---|---|---|
| `--config` | One or more configurations | `C5` |
| `--model` | A model or deployment name. `recorded` repeats a recorded trial without any model | `recorded` |
| `--scenario` | SDLC only, and required there | |
| `--trials` | Number of trials. With one trial, every message is printed | 1 |
| `--workers` | Trials that run at the same time | 1 |
| `--out` | Where the results go | `results` |

Each trial is written to `results/<benchmark>/<model>/<config>/<scenario or all>/trial-NNN.json`.

### `check`

```bash
python -m protoguard check [benchmark or folder ...]
```

Validates the protocol with nuScr and confirms that the stored `contracts.json` and `guards.json`
match it. Without an argument it checks all benchmarks.

### `draft`

```bash
python -m protoguard draft <folder> --model NAME [--roles A B C] [--rounds N]
```

A model writes `protocol.scr` from `<folder>/intent.md`. nuScr checks each draft and its message goes
back to the model, for up to `--rounds` rounds (default 8). See
[Let a model draft the protocol](protocols.md#let-a-model-draft-the-protocol).

### `compile`

```bash
python -m protoguard compile <folder>
```

Validates `protocol.scr` and writes `contracts.json`, `guards.json` and the prompts. See
[Compile](protocols.md#compile).

### `replay`

```bash
python -m protoguard replay [benchmark ...]
```

Sends the recorded trials of C2 to C5 through the monitors and counts how many follow the protocol and
how many reach its end. See [Replay](reproduce.md#replay-do-the-recorded-trials-follow-the-contracts).

### `traces`

```bash
python -m protoguard traces <file.jsonl.gz> [--show ID] [--unpack FOLDER]
```

Lists the trials of a trace file, prints one, or writes all as files. See [Data formats](data.md).

## Model settings

Any endpoint that speaks the OpenAI chat API works.

| Provider | Environment variables |
|---|---|
| OpenAI | `OPENAI_API_KEY` |
| Another compatible server | `OPENAI_API_KEY`, `OPENAI_BASE_URL` |
| Azure OpenAI or AI Foundry | `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_KEY`; or `az login` and `pip install azure-identity` |

## Experiment scripts

| Script | Commands | What it does |
|---|---|---|
| `experiments/tables.py` | `summary`, `sdlc`, `finance`, `agenticpay`, `react18`, `baselines`, or nothing for all | Rebuilds the result tables |
| `experiments/analyses.py` | | Uncertainty of the differences, cost with equal weights, cost per attempt |
| `experiments/task_correctness/outcome_checks.py` | | The outcome checks of Table 18 |
| `experiments/react18_build_test/table.py` | | Table 17 |
| `experiments/react18_build_test/check.py` | `--build-image`, `--check reference`, `--controls` | Builds the container image once; checks that the correct migration passes and that the faulty versions fail |
| `experiments/react18_build_test/run.py` | `--config C5-T --model NAME --trial N` | Runs one trial on real code. Configurations: `C1-T`, `C3-T`, `C4-T`, `C5-T` |
| `experiments/fsm/run.py` | `replay`, `reviews`, `run`, `write` | C1-FSM: replay the recorded trials, count the source reviews, run a trial, let a model write a controller |
| `experiments/defective_protocols/run.py` | `check`, `table`, `run` | Check the faulty protocols, count the recorded trials, run one as text |
| `experiments/drafting_rounds/draft.py` | `table`, `run` | Count the recorded drafting episodes, run a new one |
| `experiments/workflow_translation/check.py` | | Check the translated workflows with nuScr |
| `experiments/figure_protocols/check.py` | | Check the small protocols of Figure 1 |

[Reproduce the paper](reproduce.md) shows what each one prints.

## Tests

```bash
python -m pytest tests
```

The tests need no key. They run the recorded teams under every configuration, check the gate and the
scheduler, compare the stored contracts with what nuScr projects, and check the headline numbers of
the paper against the recorded trials. Tests that need nuScr are skipped until it is installed.

The plugins have their own tests: `npm test` in `plugins/stjp-workflows`, and
`python -m pytest plugins/protoguard-maf/tests`.
