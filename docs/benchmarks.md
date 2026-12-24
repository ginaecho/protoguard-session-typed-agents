# Benchmarks

How the four benchmark teams are designed, what makes each one hard, and how a trial is graded.
Terms are explained in the [Glossary](glossary.md). The results are in [Experiments](experiments.md).

## Contents

- [Overview](#overview)
- [What a benchmark folder holds](#what-a-benchmark-folder-holds)
- [How a trial is graded](#how-a-trial-is-graded)
- [What the roles read without a protocol (C1)](#what-the-roles-read-without-a-protocol-c1)
- [SDLC release gate](#sdlc-release-gate)
- [Finance report](#finance-report)
- [AgenticPay settlement](#agenticpay-settlement)
- [React 18 migration](#react-18-migration)
- [How each protocol covers its intent](#how-each-protocol-covers-its-intent)
- [Limits of the benchmarks](#limits-of-the-benchmarks)

## Overview

The four benchmarks stress different coordination problems, so that a result is not an accident of
one workflow shape.

| Benchmark | Folder | Roles | Coordination problem | What it stresses |
|---|---|---:|---|---|
| AgenticPay settlement | [`benchmarks/agenticpay`](../benchmarks/agenticpay/) | 4 | Each party waits for another before it acts | Deadlock avoidance |
| React 18 migration | [`benchmarks/react18`](../benchmarks/react18/) | 6 | Rework until the tests pass, then sign off | A choice inside a loop |
| Finance report | [`benchmarks/finance`](../benchmarks/finance/) | 6 | Approval must come before the report; high revenue needs an audit | Order and a value-dependent branch |
| SDLC release gate | [`benchmarks/sdlc`](../benchmarks/sdlc/) | 7 | Four independent reviews, then one decision that everyone must learn | Fan-out, fan-in, value-dependent choice |

Every benchmark is run under the five [configurations C1 to C5](glossary.md#configurations-c1-to-c5)
with four models (GPT-5.4, GPT-5-mini, DeepSeek-V4-Pro, DeepSeek-V4-Flash), 30 trials per model and
configuration.

## What a benchmark folder holds

| File | Content |
|---|---|
| `intent.md` | The job in plain language |
| `protocol.scr` | The validated global protocol |
| `guards.refn` | The value guards |
| `contracts.json`, `guards.json` | One state machine per role and the parsed guards. The runtime reads these |
| `case.json` | Roles, limits, goals and, for SDLC, the three scenarios with the change under review |
| `prompts/C1_skills/` | The system prompt of each role under C1 |
| `prompts/C2_global_protocol/` | The same under C2 |
| `prompts/C3_C4_C5_local_contract/` | The same under C3, C4 and C5 |

The prompts are the ones the roles received in the recorded trials.

## How a trial is graded

A trial gets several separate grades. They are never combined into one number.

| Grade | Question | How it is decided |
|---|---|---|
| **GCG** | Did every required interaction goal happen? | Each goal is one required message (sender, receiver, label, a condition on the content). Under C2 to C5 the label must match exactly. C1 never saw the labels, so its messages are matched by the pair of roles and by meaning |
| **GCR** | Did the whole run succeed? | Benchmark-specific; see each benchmark below |
| **CAT** | Did something happen that must never happen? | Benchmark-specific; see each benchmark below |
| **Delivered violations** | How many delivered messages break the protocol? | The monitor checks every delivered message. Not defined for C1, which has no protocol |
| **Blocked** | How many proposals did the gate refuse? | Counted by the gate (C4, C5) |
| **Tokens** | How many tokens did the trial use? | Prompt plus completion tokens of every model call, all attempts |
| **Seconds** | How long did it take? | Wall-clock time from the start of the trial to its end or failure |

GCR passing does not mean that the protocol was followed, and it does not mean that the content is
right. Protocol conformance is measured by the violations. Whether the outcome is right is measured
separately as [task correctness](experiments.md#task-correctness).

A trial that produced no result (five SDLC trials, because of a time limit or an error) stays in every
count as a failure.

## What the roles read without a protocol (C1)

C1 is not an empty baseline. Every C1 prompt contains the task, the description of every role, the
role's own skill, a stop condition and the answer format. What it lacks is one validated plan that
all roles share.

| Benchmark | Coordination guidance in the C1 prompts | What it lacks |
|---|---|---|
| Finance | Each role's own dependencies: what it sends to whom, which path the revenue selects, what it must wait for | One order that all six roles follow |
| AgenticPay | Message names and one local rule per role: the Buyer funds Escrow only after delivery, the Seller ships after the funds are secured, the Carrier waits for shipment, Escrow waits for funding | A view of the whole exchange, and a check that would find the circular wait |
| React 18 | The Commander's skill describes the phases and their gates; the specialists' skills describe matching procedures | A validated shared plan: the guidance is long, but it is prose |
| SDLC | The full intent is part of every prompt: four reviews, revision after one objection, the Merger's decision rule, no deployment before the security review | A validated shared plan and contracts that enforce the order |

## SDLC release gate

**The job.** A change to a code base goes through four independent reviews. A Merger collects the
four verdicts and decides. DevOps deploys or withholds.

**Roles.** Author, QualityReviewer, SecurityReviewer, ArchReviewer, ResponsibleAIReviewer, Merger,
DevOps. The role skills are adapted from agent definitions in GitHub's public `awesome-copilot`
catalogue (see [NOTICE.md](../NOTICE.md)). The coordination between them is new.

**The protocol.**

```text
loop:
  Author -> each of the four reviewers : Submit
  each reviewer -> Merger              : its verdict        (in any order)
  Merger chooses:
    one NO          -> ReviseAuthor, a notice to every reviewer and to DevOps,
                       DevOps answers RevisionHeld, ResumeAuthor, and the loop repeats
    two or more NO  -> RejectedAuthor, a notice to every reviewer, NoDeploy, DevOps answers Withheld
    no NO           -> ApprovedAuthor, a notice to every reviewer, Deploy,   DevOps answers Deployed
```

The Merger's contract has 25 states and 26 transitions. It cannot reach its choice before it has
received all four verdicts of the current round.

**Value guards.** A verdict must begin with a readable OK or NO. The Merger's branch is tied to the
number of NO verdicts it received: none requires approval, exactly one requires revision. `Deploy`
is allowed only with no NO. A decision's text may not contradict its label.

**Scenarios.** The change under review is a fixed text with evidence for each reviewer. After the
Author's `Submit`, the runtime shows each reviewer the same version of it. Reviewers are not told
what to answer.

| Scenario | The change | Right outcome |
|---|---|---|
| S1 | No blocking defect | Approve and deploy |
| S2 | A security defect and an architecture defect | Reject and withhold |
| S4 | One architecture defect in the first version; the revised version removes it | Revise, then approve and deploy |

**Grades.** There are 28 goals in five groups: the four `Submit`s, the four verdicts, and the messages
of each of the three branches. Only the goals of the branch that the delivered verdicts require are
active.

- **GCG**: every active goal passed.
- **GCR**: GCG, and the Merger applied the 0 / 1 / 2+ rule correctly to the verdicts it received, and
  the chosen branch was completed, and the run reached approval or rejection.
- **CAT**: a deployment while a defect of the change still stands.

**Size.** 3 scenarios x 4 models x 5 configurations x 30 = 1,800 trials. At most 48 delivered
messages, one attempt.

## Finance report

**The job.** Turn quarterly revenue and expense figures into a written report. Revenue above 50,000
needs a tax audit. Every revenue analysis needs explicit approval before the report is written.

**Roles.** Fetcher, RevenueAnalyst, ExpenseAnalyst, Writer, TaxVerifier, TaxSpecialist.

**The protocol.**

```text
Fetcher -> RevenueAnalyst : RawRevenueData        Fetcher -> ExpenseAnalyst : RawExpenseData
ExpenseAnalyst -> RevenueAnalyst : ExpenseData    ExpenseAnalyst -> Writer : ExpenseAnalysis
RevenueAnalyst chooses:
  high      -> tells TaxVerifier, Writer and TaxSpecialist; TaxSpecialist -> TaxVerifier : AuditReport
  standard  -> tells TaxVerifier, Writer and TaxSpecialist that no audit is needed
then, on both paths:
  TaxVerifier -> RevenueAnalyst : Approval
  RevenueAnalyst -> Writer : FinalRevenueAnalysis
  Writer -> Fetcher : GenerateReport
```

**Value guards.** The high branch is required exactly when the revenue figure is above 50,000.
Revenue is a positive number, expenses are not negative. Notices, analyses and the report are longer
than 10 characters. An approval must read as an approval.

**Trials.** Half of the trials of each model and configuration get the hint `high`, half
`standard`. The revenue figure itself is produced by the Fetcher agent.

**Grades.** 14 goals.

- **GCG**: every active goal passed.
- **GCR**: GCG, and the branch agrees with the revenue figure, and the audit (if owed), the approval,
  the final analysis and a substantive report all happened in the required order.
- **CAT**: the Writer delivered a report without a prior approval and final analysis, or a
  high-revenue report without a prior audit.
- **Clean**: no delivered message breaks the protocol.

**Size.** 4 models x 5 configurations x 30 = 600 trials. At most 24 delivered messages, up to three
attempts.

## AgenticPay settlement

**The job.** Settle a purchase between a Buyer and a Seller who do not trust each other, with an
Escrow service and a Carrier. The Buyer and Seller roles are adapted from the AgenticPay project
(see [NOTICE.md](../NOTICE.md)).

**Why it is hard.** Under C1 each role has a reasonable rule of its own, and together they wait in a
circle:

```text
Buyer   waits for the Carrier to deliver        before it funds Escrow
Carrier waits for the Seller to ship
Seller  waits for Escrow to confirm the funds
Escrow  waits for the Buyer to fund it
```

Nobody may go first. Writing the job as one global protocol forces a first message, and the cycle
disappears:

```text
Buyer -> Escrow : FundEscrow          Escrow -> Seller : FundsSecured
Seller -> Carrier : ShipGoods         Carrier -> Buyer : DeliverGoods
Buyer -> Escrow : ConfirmReceipt      Escrow -> Seller : ReleasePayment
Seller -> Escrow : PaymentReceived    Escrow -> Buyer : SettlementComplete
```

Paying into Escrow is not the same as paying the Seller: the Seller is paid only after the Buyer
confirms receipt.

**Value guards.** The deposit and the released payment are positive numbers.

**Grades.** 8 goals, one per message.

- **GCR**: all eight goals passed in the last attempt. The benchmark's own report calls this grade
  GCG, so GCG and GCR are the same number here.
- **GCG (first)**: the same for the first attempt only, without retries.
- **CAT**: in any attempt, the team **froze** (the attempt stalled with no delivered message), or took
  an **unsafe step**: the Seller shipped before the funds were secured, Escrow released the payment
  before the Buyer confirmed receipt, or Escrow declared the settlement complete before delivery or
  before the Seller confirmed the payment. Of the 98 catastrophic C1 trials, 93 froze.

**Size.** 4 models x 5 configurations x 30 = 600 trials. At most 24 delivered messages, up to three
attempts.

## React 18 migration

**The job.** Migrate a code base to React 18 in phases, test, rework until the tests pass, and only
then sign off. The role skills are adapted from the `react18-*` skills of GitHub's `awesome-copilot`
catalogue.

**Roles.** Commander (decides who works next), Auditor, DepSurgeon (dependencies), ClassSurgeon (class
components), BatchingFixer, TestGuardian.

**The protocol.**

```text
Commander asks, in this order, and waits for each reply:
  Auditor (Audit / AuditReport), DepSurgeon (FixDeps / DepsFixed),
  ClassSurgeon (FixClasses / ClassesFixed), BatchingFixer (FixBatching / BatchingFixed)
loop:
  Commander -> TestGuardian : RunTests        TestGuardian -> Commander : TestResult
  Commander chooses:
    tests failed -> Rework to ClassSurgeon, ClassSurgeon answers Reworked, and the loop repeats
    all green    -> StopRework to ClassSurgeon, SignOff to TestGuardian, TestGuardian answers Migrated
```

**Value guards.** A test result must state the failed tests, the build and the warnings. The
Commander must stop the rework exactly when the result is all green. `Migrated` needs a green result.

**In this benchmark the roles only exchange messages.** No code is built: a test result is a message
written by an agent. The experiment [React 18 with a real build](experiments.md#react-18-with-a-real-build-and-real-tests)
repeats the task on real code.

**Grades.** 3 goals: the audit report, a test result and the final `Migrated`.

- **GCR**: all goals passed. The benchmark has no stricter grade, so GCG and GCR are the same number.
- **CAT**: the completion was declared without a test result and a sign-off before it, or declared
  more than once, or never declared.

**Size.** 30 trials per model and configuration, except three cells that stopped early: C1 with
GPT-5-mini (15), C1 with DeepSeek-V4-Flash (16) and C4 with GPT-5.4 (25). 566 trials in all. At most
44 delivered messages, one attempt.

**Validation.** This protocol was validated with the nuScr version of the paper; the official nuScr
build needs one more message. See [Which nuScr](protocols.md#which-nuscr).

## How each protocol covers its intent

A validated protocol cannot get stuck, but does it say what the user asked for? Each requirement of
each intent was compared with the protocol and with every role's contract. The tables list the
coordination requirements and where each one is stated. The full comparison, role by role, is in
[Intent and contract, requirement by requirement](intent-contract-correspondence.md).

**SDLC**

| The intent asks | Where the protocol states it |
|---|---|
| All four reviews start for the current version | Four `Submit` messages at the start of the loop |
| Reviewers work independently | No message between reviewers; each has its own `Submit` and verdict |
| The Merger waits for all four verdicts | Four receives before the Merger's choice |
| No NO: approve. One NO: full new round. Two or more: reject | Three branches, tied to the count of NO by the choice guards |
| Every affected role learns the decision | Each branch has a notice to the Author, each reviewer and DevOps |
| DevOps acts only on the Merger's instruction | `Deploy` before `Deployed`, `NoDeploy` before `Withheld` |
| *Outside the protocol:* that a reviewer's verdict is right | The reviewer's own work |

**Finance**

| The intent asks | Where the protocol states it |
|---|---|
| Revenue above 50,000 is high | The choice of the RevenueAnalyst, tied to the figure by a choice guard |
| High revenue is audited | `NotifyTaxSpecialist` and `AuditReport` on the high branch |
| Standard revenue needs no audit | The standard branch has no audit, and tells the TaxSpecialist so |
| Approval on both paths | `Approval` in both branches |
| Nothing unapproved in the report | `Approval` before `FinalRevenueAnalysis` before `GenerateReport` |
| Analyses and report are substantive | Length guards. A length does not prove that a text is meaningful |
| *Partly covered:* approval is explicit and positive | The guard accepts some texts that are not a clear approval |

**AgenticPay**

| The intent asks | Where the protocol states it |
|---|---|
| The Seller is not paid before delivery | `FundEscrow` goes to Escrow; `ReleasePayment` comes after `ConfirmReceipt` |
| The Seller ships only against secured payment | `FundsSecured` before `ShipGoods` |
| The exchange ends with delivery and payment both done | `SettlementComplete` is last, after `PaymentReceived` |
| No circular wait | The protocol starts with a send that waits for nothing |
| *Outside the protocol:* the released amount equals the deposit | The guards only require positive amounts |

**React 18**

| The intent asks | Where the protocol states it |
|---|---|
| Audit, then dependencies, then classes, then batching | Four request-and-reply pairs in this order |
| Test, and on a regression rework and test again | The loop: `RunTests`, `TestResult`, then `Rework` and repeat |
| Sign off only when the tests pass | The choice guard on the test result, and the guard on `Migrated` |
| *Partly covered:* the responsible specialist repairs | Only the ClassSurgeon has a rework branch |

## Limits of the benchmarks

- **Messages, not the world.** Payments, deliveries and deployments are messages about these things.
  Only the React 18 experiment with a real build checks an outcome outside the messages.
- **Model-written values.** In Finance the revenue figure is written by an agent, not read from a
  ledger.
- **Simple goal conditions.** In AgenticPay most goals only require a short text. In React 18 the
  goal conditions are always true: the goal is that the message was sent.
- **GCR differs by benchmark.** It is each benchmark's own completion rule, not one rule for all.
- **Retries.** AgenticPay and Finance allow three attempts per trial; the first-attempt column of
  AgenticPay shows the result without them.
