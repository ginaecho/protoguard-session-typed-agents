# ProtoGuard

**Safe and token-efficient LLM agent interaction through formal protocols.**

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.21629710.svg)](https://doi.org/10.5281/zenodo.21629710)

<p align="center">
  <img src="assets/protoguard_governance_loop.gif" width="900"
       alt="ProtoGuard coordinates three agents, two processes and two tools. The gate blocks attempts to deliver a result before the checks and the approval are done.">
</p>

ProtoGuard checks how a team of LLM agents works together before it runs, and enforces it while it
runs. An LLM drafts a global protocol. nuScr validates it and projects one local contract for each
role. At run time, plain code does the rest: a **monitor** follows every contract, a **gate** stops
a message that breaks the protocol before it is delivered, and a **scheduler** calls only the roles
that may act.

This repository holds the [paper](https://arxiv.org/pdf/2612.48936) (ICLR 2027), its code, its benchmarks and its recorded trials.

## Contents

- [What is in this repository](#what-is-in-this-repository)
- [Documentation](#documentation)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Rebuild the paper's results](#rebuild-the-papers-results)
- [Run the benchmarks with a model](#run-the-benchmarks-with-a-model)
- [Validate a protocol](#validate-a-protocol)
- [Build your own team](#build-your-own-team)
- [What it guarantees](#what-it-guarantees)
- [Tests](#tests)
- [Citation](#citation)
- [License](#license)

## What is in this repository

| Folder | What it holds |
|---|---|
| [`protoguard/`](protoguard/) | The core: drafting, validation, contracts, monitor, gate, scheduler, grading |
| [`benchmarks/`](benchmarks/) | SDLC release gate, Finance, AgenticPay and React 18 |
| [`experiments/`](experiments/) | Every experiment of the paper, its recorded trials, and the scripts that rebuild the results |
| [`plugins/`](plugins/) | ProtoGuard for Claude Code, GitHub Copilot and Microsoft Agent Framework |
| [`examples/`](examples/refund/) | A small team to copy for your own |
| [`docs/`](docs/) | The documentation |
| [`paper/`](paper/) | The paper: [`main_arxiv.pdf`](paper/main_arxiv.pdf) |

## Documentation

| Page | Read it to learn |
|---|---|
| [Concepts](docs/concepts.md) | The problem and how the parts fit together |
| [Glossary](docs/glossary.md) | Every term, in one or two sentences |
| [Writing a protocol](docs/protocols.md) | The protocol language, value guards and the files of a team |
| [The runtime](docs/runtime.md) | Turns, the gate, the scheduler, limits, and what is guaranteed |
| [Benchmarks](docs/benchmarks.md) | How the four benchmarks are designed and graded |
| [Experiments](docs/experiments.md) | Every experiment: question, method, size and result |
| [Reproduce the paper](docs/reproduce.md) | Each table and number of the paper with the command that rebuilds it |
| [Data formats](docs/data.md) | What is inside the recorded trial files |
| [Command reference](docs/cli.md) | Every command and script |
| [Plugins](docs/plugins.md) | ProtoGuard in Claude Code, GitHub Copilot and Microsoft Agent Framework |

## How it works

![A global protocol is validated and projected into one local contract per role. At run time the scheduler picks a role that may send, the gate checks its proposal against the contracts, and only an accepted message is delivered. Access to real tools needs its own authorization.](assets/runtime-governance.svg)

1. **Before the run**, nuScr validates the global protocol and projects one contract for each role.
2. **During the run**, the scheduler picks a role that may send, and the gate tests its proposal on a
   copy of the state. An accepted message is delivered. A rejected one changes nothing, and the role
   reads why.
3. **Real tools need their own permission.** The protocol says when a tool may be asked. It does not
   grant access to the tool's data.

[Concepts](docs/concepts.md) explains each step.

## Quick start

You need Python 3.11 or later. These steps need no API key.

```bash
git clone https://github.com/ginaecho/protoguard-session-typed-agents.git
```

```bash
cd protoguard-session-typed-agents
```

```bash
python -m protoguard demo
```

The demo runs one recorded SDLC team three times. Every role proposes its next message whenever it
is asked, ready or not:

| | Delivered violations | Blocked | Role calls | Result |
|---|---:|---:|---:|---|
| C3: contracts in the prompts only | 4 | 0 | 56 | stalls |
| C4: with the gate | 0 | 17 | 63 | finishes |
| C5: with the gate and the scheduler | 0 | 0 | 15 | finishes |

## Rebuild the paper's results

```bash
python experiments/tables.py
```

This recomputes the headline numbers of Section 5 and Tables 4 to 9 and 12 to 15 from the recorded
trials. [Reproduce the paper](docs/reproduce.md) lists the command for every other table and number,
and [`experiments/`](experiments/) lists what is recorded.

## Run the benchmarks with a model

```bash
pip install -r requirements.txt
```

Set the variables of your provider. Any OpenAI-compatible endpoint works:

| Provider | Variables |
|---|---|
| OpenAI | `OPENAI_API_KEY` |
| Another compatible server | `OPENAI_API_KEY`, `OPENAI_BASE_URL` |
| Azure OpenAI or AI Foundry | `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_KEY`; or `az login` and `pip install azure-identity` |

```bash
python -m protoguard run sdlc --scenario S2 --config C5 --model gpt-5.4
```

```bash
python -m protoguard run finance --config C1 C2 C3 C4 C5 --model gpt-5.4 --trials 30 --workers 5
```

The benchmarks are `sdlc` (with `--scenario S1`, `S2` or `S4`), `finance`, `agenticpay` and `react18`.
Results go to `results/`. The configurations add one mechanism at a time:

| | What the roles read | Gate | Scheduler |
|---|---|---|---|
| C1 | role instructions, no protocol | | |
| C2 | the global protocol | | |
| C3 | their own local contract | | |
| C4 | their own local contract | yes | |
| C5 | their own local contract | yes | yes |

Without `--model`, `run` repeats a recorded trial and calls no model.

## Validate a protocol

Validation needs Node.js 18 or later and nuScr. Install nuScr once:

```bash
node plugins/stjp-workflows/bin/stjp.js setup
```

If `nuscr.dev` is blocked on your network, download
[the same file from nuScr's repository](https://raw.githubusercontent.com/nuscr/nuscr/gh-pages/live.bc.js)
and add `--from live.bc.js`. Then check the benchmark protocols:

```bash
python -m protoguard check
```

## Build your own team

1. Copy [`examples/refund/`](examples/refund/) and edit three files:
   `protocol.scr` (who sends what to whom, and where someone decides), `guards.refn` (rules on
   message values) and `case.json` (roles, briefs, goals). Or write the job into `intent.md` and let
   a model draft the protocol; nuScr's messages guide its repairs:

   ```bash
   python -m protoguard draft examples/refund --model gpt-5.4
   ```

2. Compile it. nuScr validates the protocol and tells you what is wrong. If it is valid, the
   command writes the contracts and the prompts:

   ```bash
   python -m protoguard compile examples/refund
   ```

3. Run it:

   ```bash
   python -m protoguard run examples/refund --config C5 --model gpt-5.4
   ```

[Writing a protocol](docs/protocols.md) explains every file. To use ProtoGuard inside Claude Code or
GitHub Copilot, see the [plugin](plugins/stjp-workflows/README.md).

## What it guarantees

Under C4 and C5, no message that breaks the protocol or a value guard is delivered. ProtoGuard does
not check that the content of an answer is true, and a valid protocol can still describe the wrong
process. [The runtime](docs/runtime.md#what-is-guaranteed) states this precisely.

## Tests

```bash
pip install pytest
```

```bash
python -m pytest tests
```

## Citation

Cite the paper. [`CITATION.cff`](CITATION.cff) holds the entry, and GitHub shows it under
**Cite this repository**. Every release is archived on Zenodo under the DOI
[10.5281/zenodo.21629710](https://doi.org/10.5281/zenodo.21629710), which resolves to the latest
version. Version 1.0.0 was released under the name Session-Typed Skills.

## License

[MIT](LICENSE). Some benchmark texts are adapted from other projects; see [NOTICE.md](NOTICE.md).
