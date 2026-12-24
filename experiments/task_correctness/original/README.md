# Task correctness: is a completed trial also a correct outcome?

**Question (reviewer hWvs, R2-W2 and R2-Q2).** The paper's success rate (GCR)
mostly checks which messages were sent and in which order. Does a trial that
passes GCR also have a correct outcome?

**What is done.** Each check reads the 3,566 paper trials in
`41594_supplementary_material/stjp-artifact/evidence/*_records.jsonl.gz`.
It uses the final attempt's delivered messages. No model is called and no
historical grade is changed.

| Use case | Check | What it adds to GCR |
|---|---|---|
| SDLC | Merger's decision against the hidden answer key in `scenarios.yaml`, recorded in each trial's `scenario_grade` | Real decision correctness: the answer key is fixed by the artifact, not by the messages the agents sent |
| AgenticPay | Settlement trace: one deposit and one release message, released amount equals deposited amount, the 8 steps in causal order with the right sender and receiver, no repeated shipment, delivery or completion message. Failing GCR traces are split by cause | Protocol-consistent settlement. GCR only checks that each step occurred with a positive amount or a string longer than 5 characters. This is a message check, not a balance ledger |
| Finance | The expense figure is passed on unchanged. The final report states the exact revenue figure that was input (whole-number match, so 75000 does not match 175000). The branch matches revenue > 50,000. The approval is not a refusal. A keyword rule (`QUALIFIED`) flags qualified approvals | Value consistency through the pipeline |
| React 18 | A full `Rework` → `Reworked` → `RunTests` → `TestResult` cycle occurred. No completion step while the latest reported test result is red | Only consistency of *self-reported* results. The paper runs have no code, so no build or test can be checked |

**Run** from the repository root:

```powershell
python 41594_supplementary_material/additional/experiment/task_correctness/outcome_checks.py
```

**Output.** `outcome_checks.json` contains counts and Wilson 95% intervals.
`outcome_checks_tables.md` contains the same tables as text.

**Limits.**

- Message previews of 1,024 Finance payloads and 168 SDLC payloads are cut
  short. A Finance report figure that is not found in a cut-short preview is
  marked "not assessable". It is not counted as a pass.
- C1 has no protocol labels. The label-based AgenticPay check can fail
  a C1 trial only because the trial used a different label. C1 GCR is 0.8%,
  so this does not change any comparison.
- The qualified-approval rule is a keyword rule. All 20 C5 hits were read by
  hand and each one states a real condition. Cut-short approval previews can
  hide further qualifiers.
- The SDLC records do not contain the paper's per-trial GCR. It is read from
  `sdlc_per_trial.csv`, described below.

## SDLC task correctness, trial by trial

An SDLC trial is task-correct when all three hold:

1. it passes GCR;
2. the Merger's release decision equals the answer key, which is fixed by the
   defects of the artifact under review (`scenarios.yaml`);
3. no catastrophic action occurs.

Conditions 2 and 3 are the answer-key grade stored in each trial record
(`scenario_grade.success`). 360 trials per configuration (three scenarios,
four models, 30 trials each):

| Configuration | GCR | Answer-key grade | Task-correct |
|---|---:|---:|---:|
| C1 | 17 | 71 | 17 (4.7%) |
| C2 | 196 | 246 | 196 (54.4%) |
| C3 | 135 | 168 | 135 (37.5%) |
| C4 | 343 | 353 | 340 (94.4%) |
| C5 | 344 | 356 | 343 (95.3%) |

Under C1, C2 and C3, every trial that passes GCR is task-correct. Three C4
trials and one C5 trial pass GCR without being task-correct. All four are
DeepSeek-V4-Pro trials of scenario S1, whose artifact is clean: a reviewer
objected, and the Merger, following the verdicts it received, asked for a
revision. The interaction is right and the release decision is not.

**Per-trial GCR.** The trial records do not hold the paper's per-trial SDLC
GCR, so `sdlc_per_trial.csv` supplies it. For C2 to C5, the paper's SDLC
grader is run on the full trace of each trial in the original run folders. It
gives 196, 135, 343 and 344 passing trials, the paper's counts. For C1, the 17
trials that pass GCR are the 17 trials with a passing goal grade in the
records; all are GPT-5.4 trials of scenario S1, the only cell with a C1
success in the paper, and all 30 trials of that cell have a passing
answer-key grade.

`sdlc_per_trial.csv` has one row per trial: configuration, model, scenario,
trial number, GCR, answer-key grade, task-correct, and the path of the trial's
record. Five trials have no result and count as failures; their scenario field
is empty. `outcome_checks.py` reads this file for the SDLC rows "GCR (paper)"
and "GCR and answer-key success (task correctness)".
