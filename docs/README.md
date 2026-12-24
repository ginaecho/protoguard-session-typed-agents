# ProtoGuard documentation

Start with the [main README](../README.md) for a five-minute tour. These pages go deeper.

## Contents

| Page | Read it to learn |
|---|---|
| [Concepts](concepts.md) | What problem ProtoGuard solves and how its parts fit together |
| [Glossary](glossary.md) | Every term used in the paper and in this repository, in one or two sentences |
| [Writing a protocol](protocols.md) | The protocol language, value guards, and the files a team folder holds |
| [The runtime](runtime.md) | What happens in a run: turns, the gate, the scheduler, limits, and what is guaranteed |
| [Benchmarks](benchmarks.md) | How the four benchmarks are designed and graded |
| [Experiments](experiments.md) | Every experiment of the paper: question, method, size and result |
| [Reproduce the paper](reproduce.md) | Each table, figure and number of the paper next to the command that rebuilds it |
| [Data formats](data.md) | What is inside the recorded trial files |
| [Command reference](cli.md) | Every command and script |
| [Plugins](plugins.md) | ProtoGuard inside Claude Code, GitHub Copilot and Microsoft Agent Framework |
| [Intent and contract, requirement by requirement](intent-contract-correspondence.md) | The full comparison of each benchmark's intent with its protocol and with every role's contract |

## Where to start

- **You want to understand the idea.** Read [Concepts](concepts.md), then run `python -m protoguard demo`.
- **You want to check the paper's numbers.** Read [Reproduce the paper](reproduce.md).
- **You want to use it for your own team.** Read [Writing a protocol](protocols.md) and [The runtime](runtime.md),
  or use a [plugin](plugins.md).
- **You met a word you do not know.** Look it up in the [Glossary](glossary.md).

## Where things are in the repository

| Folder | Content | Described in |
|---|---|---|
| [`protoguard/`](../protoguard/) | The core as a small Python package | [Concepts](concepts.md), [The runtime](runtime.md) |
| [`benchmarks/`](../benchmarks/) | The four benchmark teams | [Benchmarks](benchmarks.md) |
| [`experiments/`](../experiments/) | Recorded trials and the scripts that rebuild the results | [Experiments](experiments.md), [Data formats](data.md) |
| [`plugins/`](../plugins/) | Two ways to use ProtoGuard in other tools | [Plugins](plugins.md) |
| [`examples/`](../examples/refund/) | A three-role team to copy | [Writing a protocol](protocols.md) |
| [`tests/`](../tests/) | Offline tests of the core | [Command reference](cli.md#tests) |
| [`paper/`](../paper/) | The paper | |
