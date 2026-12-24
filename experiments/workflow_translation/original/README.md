---
title: The written workflows as protocols
description: How many of 88 LLM-written workflows correspond to a protocol the checker accepts
ms.date: 2026-11-12
---

# The written workflows as protocols

**Question.** An LLM wrote workflows as code without any validation: the
Python controllers of the C1-FSM baseline, and fixed workflows for Microsoft
Agent Framework and LangGraph. How many of those workflows would pass the
protocol checker (nuScr)?

**What is done.** Each workflow is translated into the message order it
enforces, written as a protocol. nuScr then checks that protocol. Each
workflow lands in one class: accepted, rejected, has a state where no role
may send, enforces no fixed order, or could not be translated. The
translation is done by an LLM agent (the Copilot CLI) following
`approach/TRANSLATE.md`.

**Size.** 88 workflows: the 80 Python controllers of C1-FSM and 8 fixed
framework workflows written by GPT-5.4 (4 for Microsoft Agent Framework, 4
for LangGraph). No new trials are run; the trials of each workflow come from
the runs in `../fsm/` and, for the 8 framework workflows, from that earlier
set-up, whose runs are kept on the author's machine.

The 8 fixed framework workflows are not the C1-MAF and C1-LangGraph
baselines of the rebuttal. In those baselines no workflow is written in
advance: an orchestrator agent decides the coordination during the run
(`../maf_langraph/`).

**Result.** [`REPORT.md`](REPORT.md) is the table per configuration and
class.

## `approach/` - how the workflows are translated and checked

| File | What it does |
|---|---|
| `TRANSLATE.md` | The instructions given to the translating agent. |
| `translate_all.py` | Translates every workflow and writes one folder per workflow in `runs/translations/`. |
| `scribble_normalize.py` | Rewrites a protocol into the layout nuScr can read, without changing its meaning. |
| `check_translations.py` | Runs nuScr on every translation, joins the trials of that workflow, and writes `runs/translation-results.csv` and `REPORT.md`. |

Run the scripts from the repository root, for example
`python 41594_supplementary_material/additional/experiment/workflow_translation/approach/check_translations.py`.

## `runs/` - what the translation produced

| Path | Content |
|---|---|
| `translations/<workflow>/protocol.scr` | The workflow's message order as a protocol. Absent when the translator found no fixed order to write down. |
| `translations/<workflow>/protocol.normalized.scr` | The same protocol rewritten into the layout nuScr can read, where that was needed. |
| `translations/<workflow>/notes.json` | The translator's outcome and reason. |
| `translations/<workflow>/copilot.log` | The translating agent's output. |
| `translation-results.csv` | One row per workflow: its class, nuScr's message, the translator's reason, and its trials. |

A workflow folder is named `<configuration>__<model>__<use case>__<episode>`,
for example `fsm__DeepSeek-V4-Flash__agenticpay__ep01`.

The log files (`*.log`) are kept on the local machine only; the repository
ignores them.
