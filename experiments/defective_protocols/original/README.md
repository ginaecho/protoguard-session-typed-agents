---
title: Defective protocols
description: Does the protocol checker reject a protocol that is wrong, and does that protocol fail when a team runs it
ms.date: 2026-11-12
---

# Defective protocols

**Question.** Does the protocol checker (nuScr) reject a protocol that looks
right and is wrong? And does that same protocol fail when a team of agents
runs it?

**Conclusion.** Without a formal checker such as nuScr, a workflow written
by an LLM or by a human expert can contain a fault that nobody sees, and that
fault makes the team break the workflow at run time. Testing does not
reliably find it, because the fault shows only on some branches. nuScr finds
it before any agent runs.

**What is done.** Each use case has one valid protocol and one or more
defective ones. A defective protocol is either an LLM's rejected draft or the
valid protocol with messages removed.

1. Static part: nuScr checks every protocol.
2. Run-time part: a team gets the whole protocol as text, with nothing
   enforcing it, and runs it. Only the protocol changes between runs.

**Size.** 10 protocol files (4 valid, 6 defective). 15 runs per model (Finance 3, AgenticPay 1,
React 18 2, SDLC 3 protocols in 3 scenarios), 30 trials per run, with GPT-5.4
and GPT-5.6-sol: 900 trials.

**Result.** [`REPORT.md`](REPORT.md) is the table of every run.

## The SDLC result, and how to read it

A defective SDLC protocol here is the valid protocol with the Merger's notice
to some roles removed. The notice is removed on some branches only, and each
SDLC scenario always takes the same branch:

| Scenario | Branch it always takes |
|---|---|
| No reviewer objects | approve |
| Two reviewers object | reject |
| One reviewer objects | revise, and after the correction approve |

The two defective protocols:

| Defective protocol | What is removed | Branches with the fault |
|---|---|---|
| DevOps not told | The Merger's notice to DevOps | revise and reject. The approve branch is unchanged. |
| Reviewers not told | The Merger's notice to the four reviewers | reject and approve. Every scenario ends on one of these two. |

So whether a trial meets the fault depends on its scenario.

Each cell is the number of trials that pass (GCR) out of 30, for GPT-5.4 and
then GPT-5.6-sol.

| Scenario | Valid protocol | DevOps not told | Reviewers not told |
|---|---:|---:|---:|
| No reviewer objects | 30, 30 | 30, 30 (the approve branch is unchanged) | 0, 0 |
| Two reviewers object | 27, 30 | 0, 0 | 0, 0 |
| One reviewer objects | 0, 10 | 0, 0 | 0, 0 |

How to read it:

- **A trial that takes a branch with the fault never passes.** Every cell
  where the scenario takes a faulty branch is 0, 0.
- **A trial that takes a branch without the fault passes every time.** "DevOps
  not told" passes 30 of 30 with both models when no reviewer objects,
  because that scenario takes the approve branch, which this protocol leaves
  unchanged.
- **This is why testing does not find the fault.** Someone who tested only the
  scenario where no reviewer objects would see every trial pass and take
  "DevOps not told" for a correct protocol. nuScr rejects it without running
  anything, because it checks every branch.
- **One row compares nothing.** With GPT-5.4, the scenario where one reviewer
  objects passes 0 of 30 even with the valid protocol, so its zeros under the
  defective protocols show nothing.

## `approach/` - how the trials are made and counted

| File | What it does |
|---|---|
| `protocols/` | The valid and defective protocols (`.scr`), and the goals for the LLM-written Finance draft. |
| `check_protocols.py` | Static part. Runs nuScr on every file in `protocols/` and writes `runs/nuscr-verdicts.json`. |
| `check_agenticpay_orders.py` | Static part for AgenticPay. Checks the two message orders GPT-5.4 wrote as a Microsoft Agent Framework workflow and as a LangGraph workflow, and writes `runs/agenticpay-order-verdicts.json`. |
| `run_protocol_as_text.py` | Run-time part. Runs one protocol with one model for a number of trials. |
| `run_all.sh` | Runs every protocol of every use case for one model, 30 trials each. |
| `finish.sh` | Reruns the trials that a provider fault ended, then builds the table. |
| `tabulate.py` | Counts every run and writes `runs/runtime-results.csv` and `REPORT.md`. |

Run every script from the repository root, for example
`sh 41594_supplementary_material/additional/experiment/defective_protocols/approach/run_all.sh gpt-5.4`.

## `runs/` - what the trials produced

| Path | Content |
|---|---|
| `<model>/<run>/trial-NNN.json` | One trial: the messages, why it stopped, and its tokens. |
| `<model>/<run>/summary.json` | Totals of that run. |
| `<model>/<run>.log` | The console output of that run. |
| `nuscr-verdicts.json` | nuScr's verdict and message for each protocol file. |
| `agenticpay-order-verdicts.json` | The verdict for the two AgenticPay orders. |
| `runtime-results.csv` | One row per run: how its trials ended, grades and tokens. |
| `tabulate.log` | The console output of `tabulate.py`. |

A run is named after its protocol, and for SDLC also its scenario, for
example `sdlc_bad_devops_not_told_S2`.

The log files (`*.log`) are kept on the local machine only; the repository
ignores them.
