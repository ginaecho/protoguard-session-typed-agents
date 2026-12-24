---
title: C1-FSM experiment files
description: Scripts, controllers and per-trial records of the C1-FSM baseline
ms.date: 2026-11-12
---

# C1-FSM experiment files

**Question.** How well does a team do when its workflow is a Python state
machine that an LLM wrote without any validation?

**What is done.** Four models each write five controllers per use case, 80
controllers in all. A controller decides which role may send next and which
message is accepted. Each controller then runs its trials with the same
intent, role skills, models and message limits as the paper's C1 to C5.

**Size.** 720 trials: four models, 30 trials per model, on Finance,
AgenticPay, React 18 and the three SDLC scenarios.

**The token limit.** The trials first ran with a limit of 250,000 tokens per
attempt. 80 trials stopped on that limit or had incomplete usage records.
Those 80 were run again with no token limit, with the same controllers. The
final set is the 640 trials that were unaffected plus the 80 reruns.

**Result.** [`REPORT.md`](REPORT.md) holds the tables of the final set.

## `approach/` - how the trials were made and graded

| Path | Content |
|---|---|
| `capped_campaign/` | The first campaign, with the token limit: the specification given to the controller authors (`FSM_SPEC.md`), the harness code (`source/`), its grading scripts (`audit/`) and tests (`tests/`). |
| `uncapped_rerun/` | The rerun of the 80 trials: the frozen code and configuration that ran them (`runtime-r2/`), the scripts that collected and checked them (`audit/`), and the scripts that combine the reruns with the 640 unaffected trials (`postprocess/`). |
| `grading/` | The judgments of every trial: `original/` for the first campaign, `current/` for the reruns and the combined tables, the grading rules (`grading-contract.json`) and the prices used for cost (`price-snapshot.json`). |
| `reproduce.py` | Checks the final set without any model call: every trial's hash, the stored judgments, and that the tables can be rebuilt from them. |

The judgments are packed as `approach/grading/original.zip` and
`approach/grading/current/review.zip`, because their file names are long.
`reproduce.py` unpacks both beside the zips on its first run.

Run from this folder:

```powershell
python approach\reproduce.py
```

## `runs/` - what the trials produced

| Path | Content |
|---|---|
| `<model>/<use case>/epNN/controller.py` | One LLM-written controller, with the author's input and reply beside it. |
| `<model>/<use case>/epNN/trials/<trial>/` | One trial of that controller in the final set: `result.json` and one folder per attempt with its events. |
| `campaign/` | The run manifests of the campaigns. |
| `superseded_capped/` | The 80 original trials that stopped on the token limit and were replaced. Same folder layout as above. They are kept as evidence and are not part of the final set. |
| `combined-manifest.json` | For each of the 720 trials: whether it is an original or a rerun, its file and its hash. |
| `trials.csv`, `combined-trial-grades.json` | One row per trial with its grades, tokens, cost and time. |
| `combined-summary.json` | The totals behind the report's tables. |
| `goal-coverage.json` | Per goal, in how many trials it was met. |
| `selection.json`, `execution.json`, `acquisition.json` | Which 80 trials were rerun and why, the settings of the rerun, and the token and cost record of both campaigns. |

In `combined-manifest.json`, a path that starts with `../../runs/` points to
the replaced original of that trial. That file is now under
`runs/superseded_capped/`, with the rest of the path unchanged.
