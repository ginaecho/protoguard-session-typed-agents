# The runtime

What happens when a team runs. This page follows Section 4.2 and Appendix G of the paper. Terms are
explained in the [Glossary](glossary.md).

## Contents

- [One run in short](#one-run-in-short)
- [What a role reads](#what-a-role-reads)
- [What a role answers](#what-a-role-answers)
- [The five configurations](#the-five-configurations)
- [The gate](#the-gate)
- [The scheduler](#the-scheduler)
- [After a refusal](#after-a-refusal)
- [When a run stops](#when-a-run-stops)
- [Attempts and trials](#attempts-and-trials)
- [What is guaranteed](#what-is-guaranteed)
- [Tools and data need their own permission](#tools-and-data-need-their-own-permission)
- [Try it](#try-it)

## One run in short

The runtime repeats four steps until the run stops:

1. **Pick a role.** Without the scheduler, the roles take turns in a fixed order. With the scheduler,
   only a role whose contract allows a send is picked.
2. **Call the role.** The model reads its prompt and its view, and answers with one proposal or
   with `WAIT`.
3. **Test the proposal.** With the gate, the proposal is tested on a copy of every role's monitor.
4. **Deliver or refuse.** An accepted message is delivered: it is added to the history and the
   monitors move to their next state. A refused proposal changes nothing.

The code is [`protoguard/runtime.py`](../protoguard/runtime.py), about 240 lines.

## What a role reads

- **Its system prompt**, fixed for the whole run. It differs by configuration (see below).
- **Its view**, new in every turn: the messages this role sent or received so far. A role does not see
  messages between other roles.
- With the gate on, **what its contract allows now**, for example
  `your contract currently enables: SEND AskApproval to Approver`.
- After a refusal, **the rejection diagnostic**.

## What a role answers

One JSON object:

```json
{"send_to": "Approver", "label": "AskApproval", "payload": "within policy: order 4471", "rationale": "..."}
```

or, when it has nothing to send:

```json
{"send_to": null, "label": "WAIT", "payload": "", "rationale": "..."}
```

A reply that cannot be read as such an object counts as a turn without a message.

## The five configurations

Each configuration adds one mechanism, and everything else stays the same: the task, the roles, the
material and the limits.

| | The system prompt contains | Violations | Who is called |
|---|---|---|---|
| **C1** no protocol | The task, all role descriptions, the role's own skill | not observed | every role in turn |
| **C2** global protocol | As C1, plus the whole validated protocol | recorded, delivered | every role in turn |
| **C3** local projection | The role's brief and its own local contract | recorded, delivered | every role in turn |
| **C4** + enforcement | As C3 | **blocked** | every role in turn |
| **C5** + scheduling | As C3 | **blocked** | **only a role that may send** |

The prompts that the roles received in the recorded trials are in
`benchmarks/<name>/prompts/`, one folder per kind: `C1_skills`, `C2_global_protocol` and
`C3_C4_C5_local_contract`.

## The gate

A proposal passes the gate only if all of these hold:

1. The sender's contract has a send with this label to this receiver in its current state.
2. The message is consistent with the receiver's contract.
3. Every value guard on this message holds for its payload.
4. If the message starts a branch of a choice, the choice guards allow this branch.

The test runs on copies of the monitors, so a refused proposal leaves the real state untouched. A
role that answers `WAIT` although its contract has a send enabled, and nothing to wait for, is also
refused and told to send.

## The scheduler

Under C5 the scheduler looks at every role's monitor and calls the first role, in rotation, that has
an enabled send. A role that can only wait is not called. Two effects follow:

- **Fewer calls.** Most roles are idle most of the time. Without the scheduler each of them is asked
  in every round and answers `WAIT`. This is where most of the token saving comes from.
- **Fewer early proposals.** A role that is not asked cannot propose a message too early.

When no role has an enabled send and the protocol is not finished, the run stops as `no_enabled_sender`.

## After a refusal

The refused role reads a diagnostic on its next turn. In the refund example, a Clerk that tries to
tell the customer the outcome before asking the Approver reads:

```text
CONTRACT MONITOR - your previous action (Refunded to Customer) was REJECTED and NOT delivered.
Reason: Role Clerk at state 1: got send Customer!Refunded, expected one of ['Approver!AskApproval']
Expected here: ['Approver!AskApproval']
Choose one enabled contract-compliant SEND now.
```

`Approver!AskApproval` reads "send `AskApproval` to the Approver"; `?` in place of `!` means receive.

It can then propose again. Runs finish despite many refusals: under C4 the gate blocked 3,908
proposals in the SDLC benchmark, and 95.3% of those trials still succeeded.

## When a run stops

| Reason | When |
|---|---|
| `terminal` / `complete` | A terminal message was delivered and every contract reached its end |
| `stalled` | More than twice as many turns in a row as there are roles passed without a delivered message. A `WAIT`, an unreadable reply and a refused proposal all count |
| `max_messages` | The limit on delivered messages was reached: 24 for Finance and AgenticPay, 44 for React 18, 48 for SDLC |
| `no_enabled_sender` | C5 only: no role may send and the protocol is not finished |

All five configurations share these limits. There is no limit on tokens.

## Attempts and trials

A **trial** of Finance or AgenticPay may take up to three **attempts**: if an attempt does not reach
every goal, the team starts again from the beginning. React 18 and SDLC take one attempt. Tokens and
calls of all attempts are counted. The AgenticPay table of the paper shows the first attempt
separately.

## What is guaranteed

With the gate (C4 and C5):

| Property | Statement | Condition |
|---|---|---|
| **Safety** | No proposal that breaks the protocol or a value guard is delivered, and none advances the protocol state | none |
| **Bounded retry** | A refused agent reads why and can propose again until the attempt ends | none |
| **Weak fairness** (C5) | A role that stays enabled is eventually called | model calls return and the run continues |
| **Progress** | The run moves forward | enabled agents propose allowed messages within the limits; otherwise the run ends as a recorded failure |

Not covered: whether a payload is true, and whether the protocol describes the process you wanted.

## Tools and data need their own permission

A role can be a tool or a program, for example a database. The protocol then says **when** the tool
may be asked. It does not give access to the tool's data. Access needs real credentials and the
resource's own permission check on every request. A message in which a model writes
`authorized=true` is not a permission. The [plugin](plugins.md) implements roles that are tools.

## Try it

No API key is needed:

```bash
python -m protoguard demo
```

The demo runs one recorded SDLC team under C3, C4 and C5. Every role proposes its next message
whenever it is asked, ready or not, and each delivered or blocked message is printed.

| | Delivered violations | Blocked | Role calls | Result |
|---|---:|---:|---:|---|
| C3 | 4 | 0 | 56 | stalls |
| C4 | 0 | 17 | 63 | finishes |
| C5 | 0 | 0 | 15 | finishes |

With a model:

```bash
python -m protoguard run sdlc --scenario S2 --config C5 --model gpt-5.4
```
