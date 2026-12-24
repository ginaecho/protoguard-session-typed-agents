---
title: Faithfulness method and iterative repair evidence
description: Plain-English definitions, calculations, repair steps, and four-case iteration results.
ms.date: 2026-09-17
---

# Faithfulness method and iterative repair evidence

## Short answer

We measure whether a Scribble protocol preserves its source intent.

We measure two directions:

1. **Recall** checks whether the protocol includes the required behavior.
2. **Precision** checks whether the protocol adds unjustified restrictions.

We combine them as **faithfulness F1**.

nuScr validation is separate. It checks whether the protocol is formally
well-formed, balanced, and projectable. It does not change the F1 score.

The improvement method uses each assessment to produce a targeted repair.
It then assesses the complete revised protocol again. It does not keep every
revision. It rejects a revision that loses required behavior or formal validity.

The four development cases ended with these independent faithfulness scores:

| Case | Recall | Precision | F1 | Formal result |
|---|---:|---:|---:|---|
| Finance | 100.00 | 88.04 | 93.64 | nuScr valid |
| AgenticPay | 100.00 | 100.00 | 100.00 | nuScr valid |
| React 18 | 100.00 | 89.53 | 94.48 | nuScr valid |
| SDLC | 100.00 | 100.00 | 100.00 | nuScr valid |

These are four development trajectories. They are not a population estimate.

## A simple story

Think of the intent as a customer's full message-card game.

The customer defines which roles send each card. The customer also defines
which card must precede another card.

The Scribble protocol is the written game rulebook.

Recall asks, "Did the rulebook include every required card and rule?"

Precision asks, "Did the rulebook add a card or order that the customer did
not require?"

F1 rewards a rulebook only when both answers are strong.

nuScr asks a different question. It checks whether all roles can follow the
rulebook without a formal communication error.

The analogy has a limit. A software message can contain data and formal state.
A paper card does not show all of that information.

## Meaning of each technical part

### Intent

The **intent** is the source description of the required collaboration.

It can define:

- Required messages.
- Responsible roles.
- Required order.
- Branch conditions.
- Repeated work.
- Value constraints.
- Required completion or withholding behavior.

### Protocol

The **protocol** is the full Scribble rulebook for all roles.

### Requirement

A **requirement** is one protocol-scoped obligation from the intent.

For example, the Finance intent requires Tax Verifier approval before final
inclusion of high-revenue entries.

### Commitment

A **commitment** is one rule that the candidate protocol imposes.

The deterministic inventory extracts commitments for:

- Messages.
- Branches.
- Participant-causal order.
- Loops.
- Supported value guards.

Textual adjacency alone is not a causal commitment.

### Assessment credit

Each requirement and commitment receives one credit:

| Assessment | Credit |
|---|---:|
| `yes` | 1 |
| `partial` | 0.5 |
| `no` | 0 |
| `unknown` | Score unavailable |

An `unknown` does not mean zero. It means that the evidence cannot support a
complete score.

## How we calculate faithfulness

### Recall

Recall checks coverage of source requirements.

```text
Recall = 100 * earned requirement credit / protocol-scoped requirements
```

Suppose the source has ten requirements. Suppose eight receive `yes`, one
receives `partial`, and one receives `no`.

```text
Recall = 100 * (8 + 0.5 + 0) / 10
       = 85.00
```

Recall decreases when the protocol:

- Omits a required action.
- Assigns the action to the wrong role.
- Places the action in the wrong order.
- Uses a weak or missing value condition.
- Makes required behavior optional.

### Precision

Precision checks whether candidate commitments are grounded and compatible.

```text
Precision = 100 * earned commitment credit / extracted commitments
```

**Grounded** means that the source or a necessary implementation detail
justifies the commitment.

**Compatible** means that the commitment preserves required and permitted
source behavior.

A commitment receives the lower grounding or compatibility credit.

Suppose a candidate has 20 commitments. Suppose 18 receive `yes`, one receives
`partial`, and one receives `no`.

```text
Precision = 100 * (18 + 0.5 + 0) / 20
          = 92.50
```

Precision decreases when the protocol:

- Adds an unsupported business rule.
- Forces one order when the intent permits several orders.
- Adds a branch that blocks permitted behavior.
- Makes an optional action mandatory.
- Adds a stricter payload format than the intent requires.

### Faithfulness F1

F1 combines recall and precision.

```text
F1 = 2 * Recall * Precision / (Recall + Precision)
```

Using recall `85.00` and precision `92.50`:

```text
F1 = 2 * 85.00 * 92.50 / (85.00 + 92.50)
   = 88.59
```

F1 needs both measures for a clear reason.

A protocol can copy every requested rule and add many wrong rules. Such a
protocol can have high recall and low precision.

A protocol can contain only a few correct rules. Such a protocol can have
high precision and low recall.

F1 is high only when the protocol covers the intent and avoids unsupported
restrictions.

## What F1 does not measure

F1 does not include nuScr validation.

F1 also does not prove:

- Physical delivery.
- Real-world task success.
- Runtime conformance.
- Safety outside the stated intent.
- Statistical improvement across future cases.

The combined gate checks more than F1. It requires:

1. A complete semantic assessment.
2. Full coverage of all protocol `MUST` requirements.
3. Passing protocol witnesses.
4. No blocking contradiction or unsupported restriction.
5. nuScr validation.
6. Supported refinement validation.

A candidate can have F1 `100.00` and still fail formal validation. React 18
produced this exact result.

## The improvement approach

The method uses a source-grounded repair loop.

### Step 1: Freeze the source intent

The source requirements do not change during one trajectory.

### Step 2: Draft a complete protocol

The authoring model produces one Scribble candidate.

### Step 3: Build the two checklists

The evaluator builds:

- A source-linked requirement checklist for recall.
- A deterministic candidate commitment inventory for precision.

### Step 4: Assess the complete candidate

The semantic judge gives evidence-linked assessments.

The deterministic code checks the assessment structure. It also calculates
recall, precision, and F1.

### Step 5: Check formal validity separately

nuScr checks well-formedness, balance, and projection.

The refinement checker checks supported value guards.

### Step 6: Convert defects into repair instructions

Each repair instruction contains:

- The source obligation.
- The observed protocol defect.
- The required narrow repair.
- The behavior that the next draft must preserve.

### Step 7: Revise the complete protocol

The generator repairs the full candidate. It does not patch the score file.

### Step 8: Retain or reject the revision

The method does not maximize F1 alone.

It rejects a proposal when the proposal:

- Loses `MUST` coverage.
- Lowers semantic F1 without another required gain.
- Breaks formal validity after a valid candidate exists.
- Reintroduces a blocking contradiction or unsupported restriction.

### Step 9: Run a fresh final assessment

A passing retained candidate receives a fresh independent assessment.

The independent reviewer does not reuse the repair review answer.

## How to read the iteration tables

`Change` compares one assessed row with the preceding assessed row.

`Unknown` means that the assessment could not produce a complete score.

`Retained` means that the loop kept the proposal as its next base candidate.

`Rejected` means that the evidence remains saved, but the loop returned to
the retained candidate.

The same candidate can receive different scores in fresh reviews. Therefore,
a score change can include reviewer variation. It is not always caused only
by a protocol edit.

## Finance

### What went wrong

The first Finance candidate had two early problems.

First, a refinement used `FetchRevenueData` at Tax Verifier. Tax Verifier did
not receive that value.

Second, Tax Specialist was reachable in some paths but not unavoidable.
nuScr therefore rejected the protocol as unbalanced.

Later assessments found semantic defects. Approval messages used unconstrained
Boolean values. Some participant-local orders also exceeded the source.

### Iterations

| Step | Recall | Precision | F1 | Change | Decision | Main finding and lesson |
|---|---:|---:|---:|---:|---|---|
| Initial | Unknown | Unknown | Unknown | N/A | Retained | The guard used a value unavailable to the deciding role. Tax Specialist was not unavoidable. |
| Repair 1 | Unknown | Unknown | Unknown | N/A | Rejected | The revision changed the formal error but did not make semantic scoring complete. |
| Repair 2 | 92.86 | 68.75 | 79.01 | First score | Retained | Standard and high-revenue approvals were present, but false Boolean values could still pass. The protocol also imposed excess rules. |
| Repair 3 | 100.00 | 92.31 | 96.00 | +16.99 | Retained | The repair restored all required obligations. Remaining deductions concerned source-neutral local order choices. |
| Repair 4 | 100.00 | 93.48 | 96.63 | +0.63 | Retained | The candidate became formally valid. Precision improved after narrower ordering choices. |
| Repair 5 | 100.00 | 92.68 | 96.20 | -0.43 | Rejected | The proposal kept recall but broke formal validity and added fixed local order. |
| Final repair review | 100.00 | 89.13 | 94.25 | Fresh review | Pass | All 14 `MUST` requirements and five witnesses passed. Compatible implementation choices still reduced precision. |
| Independent review | 100.00 | 88.04 | 93.64 | -0.61 | Pass | A fresh judge gave slightly lower precision to the same final candidate. |

### What the Finance loop learned

The first complete score exposed missing value strength. The next repair made
all source obligations explicit.

The remaining issue was restraint. The protocol had to avoid treating one
local implementation order as a source requirement.

The final decrease from `94.25` to `93.64` was not a drafting regression.
It was fresh-review variation on the same candidate.

## AgenticPay

### What happened

The initial AgenticPay candidate already contained every assessed obligation.

The candidate also avoided unsupported commitments.

| Step | Recall | Precision | F1 | Change | Decision | Main finding and lesson |
|---|---:|---:|---:|---:|---|---|
| Initial repair review | 100.00 | 100.00 | 100.00 | First score | Pass | No repair was required. |
| Independent review | 100.00 | 100.00 | 100.00 | 0.00 | Pass | The fresh reviewer confirmed the complete result. |

### What the AgenticPay loop learned

An iterative method must permit zero revisions.

Extra revision is not improvement when the initial protocol is already
complete, precise, and formally valid.

## React 18

### What went wrong

React 18 showed why F1 alone cannot select a protocol.

The initial candidate had high semantic faithfulness. It also had a balance
error because Batching Specialist was reachable but not unavoidable.

Some repairs fixed one problem and caused another problem. Common failures
included:

- Losing explicit acceptance facts for zero test failures.
- Losing the required passing build.
- Losing the required zero React warning count.
- Forcing a batching restart after every dependency repair.
- Making a blocker path terminal when later recovery remained permitted.
- Assigning repair work to the wrong specialist.
- Skipping full-team reverification after repair.

### First run

| Step | Recall | Precision | F1 | Change | Decision | Main finding and lesson |
|---|---:|---:|---:|---:|---|---|
| Initial | 100.00 | 97.79 | 98.88 | First score | Retained | `MigrationStopped` was not source-required. The candidate was semantically strong but unbalanced. |
| Repair 1 | 92.11 | 96.53 | 94.26 | -4.62 | Rejected | The repair lost explicit acceptance facts. A formal repair must preserve all `MUST` requirements. |
| Repair 2 | 100.00 | 84.87 | 91.81 | -2.45 | Rejected | The draft forced batching restart and reconfirmation after every dependency repair. This overconstrained recovery. |
| Repair 3 | 100.00 | 100.00 | 100.00 | +8.19 | Retained | Semantic coverage and restraint reached the ceiling. The protocol still failed nuScr balance. |
| Repair 4 | 100.00 | 93.57 | 96.68 | -3.32 | Rejected | The draft added a needless batching notification. Its blocker branch also prevented permitted later recovery. |
| Repair 5 | 92.11 | 95.59 | 93.81 | -2.86 | Rejected | The draft again lost acceptance facts and introduced a formal role error. |

The retained `100.00` candidate was not accepted by the combined gate.
Its formal balance defect remained.

### First continuation

| Step | Recall | Precision | F1 | Change | Decision | Main finding and lesson |
|---|---:|---:|---:|---:|---|---|
| Start | 100.00 | 100.00 | 100.00 | Same candidate | Retained | The semantic ceiling candidate remained formally invalid. |
| Repair 1 | 100.00 | 94.44 | 97.14 | -2.86 | Rejected | The formal repair moved the balance problem instead of removing it. |
| Repair 2 | 89.47 | 95.83 | 92.54 | -4.60 | Rejected | The draft lost phase-completion and final acceptance obligations. |
| Repair 3 | 92.11 | 78.00 | 84.47 | -8.08 | Rejected | The draft lost required behavior and added restrictive control. |
| Repair 4 | 89.47 | 92.36 | 90.89 | +6.43 | Rejected | Precision recovered, but required acceptance behavior remained incomplete. |
| Repair 5 | 100.00 | 97.10 | 98.53 | +7.63 | Rejected | Semantic faithfulness nearly recovered, but formal validity did not. |
| Repair 6 | 92.11 | 97.86 | 94.89 | -3.64 | Rejected | The formal attempt again removed required behavior. |
| Repair 7 | 100.00 | 97.37 | 98.67 | +3.77 | Rejected | High F1 still did not solve the balance defect. |
| Repair 8 | 92.11 | 74.15 | 82.16 | -16.51 | Retained | This proposal became formally valid. The repair cost was a large semantic loss. |

The loop retained Repair 8 because formal validity improved from invalid to
valid. It did not claim that `82.16` was a better semantic result.

### Second continuation

| Step | Recall | Precision | F1 | Change | Decision | Main finding and lesson |
|---|---:|---:|---:|---:|---|---|
| Start | 92.11 | 74.15 | 82.16 | Same candidate | Retained | The candidate was valid but semantically incomplete and restrictive. |
| Repair 1 | 100.00 | 81.10 | 89.57 | +7.41 | Retained | The repair restored all required obligations while preserving formal validity. |
| Repair 2 | 100.00 | 91.76 | 95.70 | +6.14 | Rejected | Precision improved, but formal validity regressed. |
| Repair 3 | 100.00 | 89.01 | 94.19 | -1.52 | Rejected | The proposal remained formally invalid. |
| Repair 4 | 100.00 | 95.05 | 97.46 | +3.28 | Rejected | The highest continuation F1 was still formally invalid. |
| Next assessment | N/A | N/A | N/A | N/A | Stopped | Azure timed out at `precision-B0002`. The partial run was preserved. |

### Final source-grounded repair

The final targeted repair made two key changes.

First, the specialist responsible for a defect owns its repair.

Second, a repair triggers full-team reverification before final acceptance.

| Assessment | Recall | Precision | F1 | Result |
|---|---:|---:|---:|---|
| Final repair review | 100.00 | 91.86 | 95.76 | Pass |
| Independent review | 100.00 | 89.53 | 94.48 | Pass |

The independent score was `4.40` points below the initial `98.88`.

This is not a failed result. The initial candidate was formally invalid.
The final candidate was faithful enough for the semantic gate and was also
formally valid.

React 18 proves that iterative repair does not guarantee monotonic F1 growth.
It also proves that the highest F1 candidate is not always retainable.

## SDLC

### What went wrong

The SDLC intent allows four reviewers to finish in any order.

The restricted authoring language and nuScr do not support `par`.
The protocol must therefore represent all `4! = 24` reviewer orders.

The first drafts imposed one fixed reviewer order. Later repairs improved
coverage but did not represent every order.

### v5 repair run

| Step | Recall | Precision | F1 | Change | Decision | Main finding and lesson |
|---|---:|---:|---:|---:|---|---|
| Initial | 80.77 | 89.45 | 84.89 | First score | Retained | The draft omitted required alternatives and imposed a fixed reviewer order. |
| Repair 1 | 92.31 | 84.85 | 88.42 | +3.53 | Retained | Requirement coverage improved. The fixed-order problem remained. |
| Repair 2 | 92.31 | 82.97 | 87.39 | -1.03 | Rejected | The draft kept recall but added more unsupported ordering. |
| Repair 3 | 92.31 | 76.66 | 83.76 | -3.63 | Rejected | Extra commitments reduced precision without restoring complete alternatives. |
| Repair 4 | 92.31 | 81.69 | 86.68 | +2.92 | Rejected | Precision partly recovered, but the main order requirement remained incomplete. |
| Repair 5 | 92.31 | 84.29 | 88.11 | +1.44 | Rejected | The score approached Repair 1 but did not solve the capability boundary. |

### Complete 24-order candidate under v5

The next candidate enumerated all 24 reviewer orders.

It passed nuScr. Evaluator v5 gave full recall credit to the any-order
requirement.

However, v5 judged each branch-local order edge separately. It penalized an
edge in one branch without using the other 23 branches as precision context.

| Recall | Precision | F1 | Formal result | Gate result |
|---:|---:|---:|---|---|
| 92.31 | 94.78 | 93.53 | nuScr valid | Fail |

This result exposed an evaluator granularity defect. It did not show that the
complete 24-order representation was unfaithful.

### Why v6 was needed

Evaluator v6 recognizes one approved finite order set only after code proves:

1. The candidate contains exactly `n!` alternatives.
2. Every alternative contains the same events exactly once.
3. The alternatives cover every permutation.
4. Every selector is distinct.
5. Every alternative has the same continuation.

The inventory then replaces only internal member-order dependencies with one
`order_set` commitment.

All other messages, branches, loops, guards, and causal edges remain visible.

This change does not give automatic credit to apparent concurrency. Missing,
duplicate, or changed alternatives fail the deterministic check.

### v6 iterations

| Step | Recall | Precision | F1 | Change | Decision | Main finding and lesson |
|---|---:|---:|---:|---:|---|---|
| First v6 review | 92.31 | 98.95 | 95.52 | New metric version | Fail | The set was complete. Real defects remained in outcome guards and verdict format. |
| Final v6 repair review | 100.00 | 100.00 | 100.00 | +4.48 | Pass | The repair made zero, one, and two-plus `NO` outcomes exclusive. It removed the forced separator. |
| Independent v6 review | 100.00 | 100.00 | 100.00 | 0.00 | Pass | The fresh reviewer confirmed the final result. |

The final repair requires an `OK` or `NO` prefix and a nonempty reason.
It does not require a colon or hyphen.

Zero `NO` verdicts select approval.

Exactly one `NO` verdict selects revision.

Two or more `NO` verdicts select rejection.

Revision and rejection both send explicit `NoDeploy`.

Do not combine v5 and v6 into one drafting gain. They use different precision
inventory semantics for the approved order set.

## What all four cases taught us

### Recall points to missing source behavior

Finance recall identified weak approval values.

React 18 recall identified lost acceptance facts and incomplete reverification.

SDLC recall identified missing order alternatives and outcome rules.

### Precision points to added restrictions

Finance precision identified unnecessary participant-local order.

React 18 precision identified forced restarts and terminal blocker behavior.

SDLC precision first exposed a scoring granularity defect. After v6, it
identified the real separator overconstraint.

### F1 is diagnostic, not a sole acceptance rule

React 18 reached F1 `100.00` while nuScr still rejected the candidate.

Another React 18 candidate reached F1 `97.46` but lost formal validity.

The retained valid candidate at one stage had F1 `82.16`.

These results show why semantic faithfulness and formal validity need separate
fields and a combined acceptance decision.

### Repair can decrease the score

A repair can remove a requirement, add a restriction, or change reviewer
judgment. The tables preserve those decreases.

The method does not hide rejected proposals or failed service calls.

### A ceiling case needs no repair

AgenticPay stayed at `100.00`.

The correct action was to stop, not to generate needless revisions.

## Final descriptive result

The four independent final scores have this descriptive average:

| Metric | Average |
|---|---:|
| Recall | 100.00 |
| Precision | 94.39 |
| F1 | 97.03 |

This average describes four completed development cases only.

It does not prove average performance for new intents.

The planned 20-start comparative campaign has not run.

## Evidence locations

| Case or stage | Saved evidence |
|---|---|
| Finance retained loop | `.copilot\finance_repair_to_gate_20260916T181500Z` |
| Finance final review | `.copilot\finance_repair_to_gate_20260916T203000Z` |
| AgenticPay | `.copilot\agenticpay_repair_to_gate_20260916T212000Z` |
| React 18 first run | `.copilot\react18_repair_to_gate_20260916T213500Z` |
| React 18 continuation 1 | `.copilot\react18_repair_to_gate_continuation_20260916T230000Z` |
| React 18 continuation 2 | `.copilot\react18_repair_to_gate_continuation2_20260916T234000Z` |
| React 18 final review | `.copilot\react18_full_team_reverification_gate_20260917T001500Z` |
| SDLC v5 repair run | `.copilot\sdlc_repair_to_gate_20260916T223000Z` |
| SDLC complete permutation under v5 | `.copilot\sdlc_permutation_gate_20260916T231500Z` |
| SDLC first v6 review | `.copilot\sdlc_order_set_v6_20260917T053419Z` |
| SDLC final v6 review | `.copilot\sdlc_order_set_v6_20260917T054339Z` |

## Exact technical meaning

Faithfulness F1 is the harmonic mean of source-requirement recall and
candidate-commitment precision.

The repair loop uses evidence-linked semantic and formal defects to revise the
complete protocol.

nuScr validity remains a separate result. The combined gate accepts a protocol
only when the required semantic and formal conditions both pass.
