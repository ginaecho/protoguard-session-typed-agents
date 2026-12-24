# Concepts

What ProtoGuard is for, and how its parts work together. Words in *italics* are explained in the
[Glossary](glossary.md).

## Contents

- [The problem](#the-problem)
- [The idea in one paragraph](#the-idea-in-one-paragraph)
- [Background: multiparty session types](#background-multiparty-session-types)
- [The pipeline](#the-pipeline)
  - [Step 1: draft a global protocol](#step-1-draft-a-global-protocol)
  - [Step 2: validate it](#step-2-validate-it)
  - [Step 3: refine it](#step-3-refine-it)
  - [Step 4: project it into local contracts](#step-4-project-it-into-local-contracts)
  - [Step 5: run the team under the contracts](#step-5-run-the-team-under-the-contracts)
  - [Step 6: grade the run](#step-6-grade-the-run)
- [Four ways a team goes wrong](#four-ways-a-team-goes-wrong)
- [What is guaranteed and what is not](#what-is-guaranteed-and-what-is-not)
- [Where each part is in the code](#where-each-part-is-in-the-code)

## The problem

A team of LLM agents does a job by sending messages: a reviewer sends a verdict, a manager sends a
decision, a tool sends a result. Each agent can be good at its own task and the team can still fail,
because nobody checks how the messages fit together:

- An agent acts before the message it depends on has arrived.
- Two agents wait for each other, and nothing happens.
- A manager decides, and one agent is never told which way the decision went.
- Every agent is asked in every round, and most of them spend tokens to say "nothing to do".

Prompts cannot fix this reliably. A prompt is advice, and a model can ignore advice.

## The idea in one paragraph

Write down once, in a small formal language, who may send which message to whom and in which order.
A checker proves that this plan cannot get stuck and that every agent can always tell what to do
next. The plan is then split into one rulebook per agent. While the team runs, ordinary code follows
every rulebook: it lets an agent speak only when its rulebook allows it, and it throws away any
message the rulebook does not allow before another agent sees it. The agents still write the
content. The code decides the coordination.

## Background: multiparty session types

*Multiparty session types* (MPST) are a theory from programming-language research for describing
conversations between several participants.

- A **global protocol** describes the whole conversation from above: `Buyer` sends `FundEscrow` to
  `Escrow`, then `Escrow` sends `FundsSecured` to `Seller`, and so on. It can contain a **choice**
  (one role picks a branch) and a **loop** (a part that repeats).
- A **local contract** is one participant's view of the same conversation: what it may send and what
  it must wait for, in order. A local contract is a small *state machine*.
- **Projection** is the step that computes every local contract from the global protocol.
- A global protocol is **well-formed** when projection works for every role. For such a protocol the
  theory guarantees that participants who follow their local contracts never reach a deadlock and
  never receive a message they did not expect.

ProtoGuard uses the tool [nuScr](https://nuscr.dev) for validation and projection. Protocols are
written in the Scribble language (files ending in `.scr`).

## The pipeline

![The pipeline: a global protocol is validated and projected into local contracts; at run time a scheduler, the gate and the monitors govern every message.](../assets/runtime-governance.svg)

The first three steps happen once, before any run. The last three happen in every run.

### Step 1: draft a global protocol

You describe the job in plain language. This text is the *intent*. An LLM turns it into a global
protocol. You can also write the protocol by hand.

```bash
python -m protoguard draft my_team --model gpt-5.4
```

### Step 2: validate it

nuScr checks the protocol. It rejects, for example, a protocol in which a role must act differently
in two branches without being told which branch was chosen. A rejected protocol never runs.
Validation happens inside `draft` and `compile`; you do not call it separately.

### Step 3: refine it

If nuScr rejects the draft, its message goes back to the LLM, which writes a corrected draft. This
repeats until nuScr accepts one. nuScr checks structure only. Whether the accepted protocol says
what you meant is for you to read and confirm; see
[what is not guaranteed](#what-is-guaranteed-and-what-is-not).

### Step 4: project it into local contracts

`compile` validates the protocol, projects one local contract per role, reads the *value guards*,
and writes the prompt of every role. A role's prompt contains only its own contract.

```bash
python -m protoguard compile my_team
```

`python -m protoguard check my_team` validates a compiled team again and confirms that its stored
contracts still match the protocol.

### Step 5: run the team under the contracts

Three pieces of code govern the run. None of them is an LLM.

| Part | What it does |
|---|---|
| **Monitor** | Holds one state machine per role and follows every message. It knows, at each moment, what each role may send and what it waits for. |
| **Gate** | Tests each proposed message on a copy of the monitors. A message that breaks a contract or a value guard is not delivered, and the state does not change. The agent reads why and can try again. |
| **Scheduler** | Calls only a role whose contract currently allows a send. A role that can only wait is not called, so it spends no tokens. |

A **value guard** is a rule on the content of a message, for example "the amount is above zero", or
a rule that ties a choice to a value, for example "choose `HighRevenueNotification` exactly when the
revenue is above 50,000".

[The runtime](runtime.md) describes one run step by step.

### Step 6: grade the run

The same contracts grade the run afterwards. Replaying the recorded messages through the monitors
tells whether the protocol was followed. A list of *goals* tells whether the job was done.
[Benchmarks](benchmarks.md#how-a-trial-is-graded) defines the grades.

## Four ways a team goes wrong

Figure 1 of the paper shows four small examples. The protocols behind them are in
[`experiments/figure_protocols/`](../experiments/figure_protocols/).

| Fault | Example | What stops it |
|---|---|---|
| **Premature choice** | A Merger approves a release while two reviewers' objections are still on their way. | The Merger's contract has four receives before the choice, and a value guard allows `Deploy` only when no reviewer said NO. |
| **Impossible wait** | A manager picks one of two workers, then waits for a reply from both. | nuScr rejects the protocol before any run. |
| **Premature action** | An analyst sends the final analysis before it is approved. | The analyst's contract has "receive `Approval`" before "send `FinalRevenueAnalysis`". The gate refuses the early send. |
| **Circular wait** | Buyer waits for delivery, Carrier for shipment, Seller for secured funds, Escrow for the Buyer's payment. | A global protocol needs one first message, so writing it forces the cycle to be broken: the Buyer funds Escrow first. |

## What is guaranteed and what is not

With the gate on (configurations C4 and C5, see the [Glossary](glossary.md#configurations-c1-to-c5)):

- **Guaranteed.** No message that breaks the protocol or a value guard is delivered, and such a
  message never changes the state of the protocol.
- **Provided.** An agent whose message was refused reads the reason and may try again, until the
  run's limits are reached.
- **Not guaranteed.** That the run finishes. This needs agents that eventually propose an allowed
  message. If they do not, the run ends as a recorded failure, and still nothing invalid was delivered.
- **Not checked.** That the content of a message is true, and that the protocol describes the process
  you wanted. A valid protocol can describe the wrong process.

[The runtime](runtime.md#what-is-guaranteed) states these points precisely.

## Where each part is in the code

| Part | File |
|---|---|
| Drafting with nuScr's feedback | [`protoguard/drafting.py`](../protoguard/drafting.py) |
| Validation, projection, value-guard parser, prompts | [`protoguard/compiler.py`](../protoguard/compiler.py) |
| Monitor (state machines, value guards) | [`protoguard/monitor.py`](../protoguard/monitor.py) |
| Gate, scheduler, turn loop | [`protoguard/runtime.py`](../protoguard/runtime.py) |
| Grading and replay | [`protoguard/grading.py`](../protoguard/grading.py) |
| Model access, recorded teams | [`protoguard/models.py`](../protoguard/models.py) |
| Loading a team folder, the five configurations | [`protoguard/case.py`](../protoguard/case.py) |
| Command line | [`protoguard/__main__.py`](../protoguard/__main__.py) |
