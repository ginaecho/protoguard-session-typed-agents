# Benchmarks

The four teams of the paper. [docs/benchmarks.md](../docs/benchmarks.md) describes how each one is
designed and graded.

## Contents

- [The four benchmarks](#the-four-benchmarks)
- [What a folder holds](#what-a-folder-holds)
- [Run one](#run-one)
- [Check the protocols](#check-the-protocols)

## The four benchmarks

| Folder | Roles | What is hard |
|---|---:|---|
| [`sdlc`](sdlc/) | 7 | The Merger must wait for four independent reviews, then approve, revise or reject |
| [`finance`](finance/) | 6 | High revenue needs a tax audit, and approval must come before the report |
| [`agenticpay`](agenticpay/) | 4 | Buyer, Seller, Carrier and Escrow can all wait for each other |
| [`react18`](react18/) | 6 | Migration phases in order, then a loop of tests and rework until the tests pass |

The SDLC scenarios are S1 (no reviewer objects: approve), S2 (two object: reject) and S4 (one objects:
revise, then approve).

## What a folder holds

| File | Content |
|---|---|
| `intent.md` | The task in plain language |
| `protocol.scr` | The global protocol |
| `guards.refn` | Rules on message values |
| `contracts.json`, `guards.json` | One state machine per role, and the parsed rules. The runtime reads these |
| `case.json` | Roles, limits, goals and, for SDLC, the three scenarios with their review material |
| `prompts/` | The system prompts that the roles received in the recorded trials, for C1, C2 and C3 to C5 |

## Run one

Offline, repeating a recorded trial:

```bash
python -m protoguard run sdlc --scenario S2 --config C5
```

With a model (see the [main README](../README.md#run-the-benchmarks-with-a-model)):

```bash
python -m protoguard run finance --config C1 C5 --model gpt-5.4 --trials 5
```

## Check the protocols

```bash
python -m protoguard check
```

nuScr validates each protocol, and the command confirms that the stored contracts match. It skips
`react18`: the paper validated that protocol with a research version of nuScr, and the official build
needs one more message. [docs/protocols.md](../docs/protocols.md#which-nuscr) explains the difference.
