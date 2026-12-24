---
title: Drafting rounds
description: How often an LLM's first protocol draft is valid, and how many rounds of checker feedback it needs
ms.date: 2026-11-12
---

# Drafting rounds

**How this answers Reviewer 2 on intent fidelity (R2-W2).** The reviewer
noted that

> "the main experiments use protocols that have already passed static validation, but do not fully evaluate whether these protocols correctly capture the original user requirements."

This experiment answers it for protocols drafted from the intent: when an LLM writes a
protocol from the use case's intent and nuScr's feedback guides it to a valid
one, the accepted protocol keeps the intent in 71 of 72 cases (`runs/intent-check.csv` has one row per episode).
The audit in
[`../../SUPPLEMENTARY_INTENT_CONTRACT_CORRESPONDENCE.md`](../../SUPPLEMENTARY_INTENT_CONTRACT_CORRESPONDENCE.md)
answers it for the protocols used in the experiments, requirement by
requirement.

**Question.** How often is an LLM's first protocol draft valid? When it is
not, how many rounds of feedback from the protocol checker (nuScr) does the
LLM need to reach a valid one?

**What is done.** The model writes a protocol from the use case's intent.
nuScr checks it. If nuScr rejects it, nuScr's message goes back to the model,
which writes a new draft. This repeats for at most 8 rounds. Nothing is
carried over from one episode to the next. Accepted protocols for Finance and
SDLC are also checked against rules taken from the intent.

**Size.** One run of this loop is an episode. 4 use cases, 10 episodes per
use case, with GPT-5.4 and GPT-5.6-sol: 80 episodes.

**Result.** [`REPORT.md`](REPORT.md) is the table per model and use case.

## Rounds needed to reach a valid protocol

Each cell is the share of episodes in which nuScr had accepted a draft by that round. Round 1 is the
first draft, with no feedback. "All four use cases" counts the 40 episodes of that model together.
Source: `runs/results.csv`, column `valid_at_round`.

**GPT-5.4**

| Use case | Episodes | Round 1 | Within 2 rounds | Within 3 rounds | Within 4 rounds | Within 8 rounds |
|---|---:|---:|---:|---:|---:|---:|
| AgenticPay | 10 | 100% | 100% | 100% | 100% | 100% |
| Finance | 10 | 0% | 0% | 50% | 70% | 90% |
| React 18 | 10 | 0% | 0% | 40% | 70% | 90% |
| SDLC | 10 | 0% | 10% | 20% | 30% | 40% |
| **All four use cases** | 40 | **25%** | **27.5%** | **52.5%** | **67.5%** | **80%** |

**GPT-5.6-sol**

| Use case | Episodes | Round 1 | Within 2 rounds | Within 3 rounds | Within 4 rounds | Within 8 rounds |
|---|---:|---:|---:|---:|---:|---:|
| AgenticPay | 10 | 100% | 100% | 100% | 100% | 100% |
| Finance | 10 | 20% | 100% | 100% | 100% | 100% |
| React 18 | 10 | 20% | 80% | 100% | 100% | 100% |
| SDLC | 10 | 30% | 40% | 60% | 100% | 100% |
| **All four use cases** | 40 | **42.5%** | **80%** | **90%** | **100%** | **100%** |

## `approach/` - how the drafts are made and checked

| File | What it does |
|---|---|
| `draft_rounds.py` | Runs the drafting episodes for one model and writes `runs/results.csv`. |
| `intent_check.py` | Checks each accepted protocol against the intent rules and writes `runs/intent-check.csv` and `REPORT.md`. |

Both scripts use `scribble_normalize.py` from
`../workflow_translation/approach/`. Run them from the repository root, for
example
`python 41594_supplementary_material/additional/experiment/drafting_rounds/approach/draft_rounds.py --model gpt-5.4`.

## `runs/` - what the episodes produced

| Path | Content |
|---|---|
| `<model>/<use case>/<nn>/round-k.scr` | The draft of round k of episode nn. |
| `<model>/<use case>/<nn>/round-k.normalized.scr` | The same draft rewritten into the layout nuScr can read, where that was needed. |
| `<model>/<use case>/<nn>/episode.json` | The record of the episode: nuScr's verdict and message for every round, the round that was accepted, tokens. |
| `results.csv` | One row per episode. |
| `intent-check.csv` | One row per episode, with the intent check of its accepted protocol. |
| `gpt-5.4.log`, `gpt-5.6-sol.log`, `gpt-5.4-finance-redo.log` | The console output of the drafting runs. |

The log files (`*.log`) are kept on the local machine only; the repository
ignores them.
