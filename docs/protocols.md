# Writing a protocol

How to describe a team so that ProtoGuard can check it and run it. Words such as *role*, *label* and
*contract* are explained in the [Glossary](glossary.md).

## Contents

- [The files of a team](#the-files-of-a-team)
- [The protocol file](#the-protocol-file)
  - [Messages](#messages)
  - [A choice](#a-choice)
  - [A loop](#a-loop)
  - [What nuScr rejects](#what-nuscr-rejects)
- [Value guards](#value-guards)
  - [A rule on one message](#a-rule-on-one-message)
  - [A rule on a choice](#a-rule-on-a-choice)
  - [What an expression may contain](#what-an-expression-may-contain)
- [The team description](#the-team-description)
- [Compile](#compile)
- [What a local contract looks like](#what-a-local-contract-looks-like)
- [Let a model draft the protocol](#let-a-model-draft-the-protocol)
- [Which nuScr](#which-nuscr)

## The files of a team

A team is a folder. [`examples/refund/`](../examples/refund/) is the smallest one. You write the
first three files; `compile` writes the rest.

| File | Who writes it | Content |
|---|---|---|
| `protocol.scr` | you, or a model with `draft` | The global protocol |
| `guards.refn` | you (optional) | Value guards: rules on what messages contain |
| `case.json` | you | Roles, what each role does, limits and goals |
| `intent.md` | you (needed only for `draft`) | The job in plain language |
| `contracts.json` | `compile` | One state machine per role. The runtime reads this |
| `guards.json` | `compile` | The parsed value guards. The runtime reads this |
| `prompts/C3_C4_C5_local_contract/<Role>.md` | `compile` | The system prompt of each role |

## The protocol file

The protocol is written in the Scribble language. This is the refund example:

```scribble
module refund;

data <java> "java.lang.String" from "rt.jar" as String;

global protocol Refund(role Customer, role Clerk, role Approver) {
    Request(String) from Customer to Clerk;
    AskApproval(String) from Clerk to Approver;
    choice at Approver {
        Approve(String) from Approver to Clerk;
        Refunded(String) from Clerk to Customer;
    } or {
        Reject(String) from Approver to Clerk;
        Refused(String) from Clerk to Customer;
    }
}
```

The first two lines are fixed headers: a module name, and the declaration of the payload type
`String`. Use the `data` line for `Double` in the same way if a message carries a number.

### Messages

```scribble
Label(Type) from Sender to Receiver;
```

Every message has one sender, one receiver, a label and a payload type. Messages happen in the order
written. To tell several roles the same thing, write one message per receiver.

Messages of roles that do not depend on each other may arrive in any order at run time. In the SDLC
benchmark the four reviewers' verdicts are written one after the other, and the Merger accepts them
in whatever order they come.

### A choice

```scribble
choice at Role {
    ...first branch...
} or {
    ...second branch...
}
```

`Role` decides. Each branch must start with a message **sent by that role**, and the branches must
start with **different labels**, so that the receiver can tell which branch was taken. Every other
role that behaves differently in the branches must receive a message that tells it the branch,
before it has to act.

### A loop

```scribble
rec ReviewLoop {
    ...
    choice at Merger {
        ...
        continue ReviewLoop;      // go round again
    } or {
        ...                       // leave the loop
    }
}
```

`continue` must be the last statement of its branch.

### What nuScr rejects

| Fault | Why it is a fault | Repair |
|---|---|---|
| A role acts differently in two branches but is not told which one was chosen | It cannot know what to do | Send it a message with a different label in each branch |
| A role waits for a reply from a role that was not asked in this branch | The reply never comes | Ask it, or tell it explicitly that it is not needed |
| Two branches start with the same label | The receiver cannot tell them apart | Use different labels |
| Messages written after a choice or a loop | nuScr does not read this form | Move them into the end of every branch |

The last repair is done for you by `draft` and by the experiment scripts
([`protoguard/normalize.py`](../protoguard/normalize.py)).

## Value guards

A protocol fixes who sends what and when. A value guard adds a rule about the **content**. Guards
are checked by code at the gate, never by a model. The file is `guards.refn`. Lines that start with
`#` are comments.

### A rule on one message

```text
[Customer -> Clerk : Request]
type: str
require: len(x) > 10
```

`x` is the payload. `type` is `str`, `float` or `int`; the payload must be readable as that type.
Each `require` line is a condition that must hold. A message that fails is not delivered.

### A rule on a choice

```text
[choice at Approver]
when: contains(AskApproval.lower(), "within policy")
require: Approve
over: Reject
```

Read it as: when the condition holds, the Approver must send `Approve` and may not send `Reject`.
In the condition, a label stands for the payload of that message as the role received it. A guard
whose evidence has not arrived yet blocks the choice, and evidence from an earlier round of a loop
does not count for the next round.

### What an expression may contain

Comparisons, `and`, `or`, `not`, arithmetic, `in`, text and number constants, and these functions:

| Function | True when |
|---|---|
| `len(x)` | (gives the length of the text) |
| `float(x)`, `int(x)` | (reads the text as a number) |
| `contains(x, "text")` | `x` contains the text |
| `startswith(x, "text")`, `endswith(x, "text")` | `x` starts or ends with the text |
| `matches("pattern", x)` | the whole of `x` matches the regular expression |
| `no_count(a, b, ...)` | (counts how many of the given verdict texts begin with a NO) |
| `x.lower()`, `x.upper()`, `x.strip()` | (the text in lower case, in upper case, without outer spaces) |

Anything else is refused when the file is read, so a guard cannot run arbitrary code.

## The team description

`case.json` of the refund example, shortened:

```json
{
 "case_id": "refund",
 "roles": ["Customer", "Clerk", "Approver"],
 "terminal_labels": ["Refunded", "Refused"],
 "max_messages": 12,
 "role_descriptions": {"Clerk": "checks the request against the policy, asks for approval, ..."},
 "role_briefs": {"Clerk": "Goods that arrive broken can be refunded within 14 days. ..."},
 "goals": [
  {"id": "G1", "description": "the approver was asked", "predicate": "len(x) > 5",
   "anchor": {"sender": "Clerk", "receiver": "Approver", "label": "AskApproval"}}
 ]
}
```

| Field | Meaning |
|---|---|
| `roles` | The roles, the same names as in the protocol. The first one is asked first |
| `terminal_labels` | Labels that end the job |
| `max_messages` | The run stops after this many delivered messages |
| `attempts` | How many fresh attempts a trial may take (default 1) |
| `role_descriptions` | One line per role, shown to every role |
| `role_briefs` | What each role knows and must do. Shown only to that role |
| `goals` | The messages that must happen for the job to count as done. `branch_entry` marks a goal that applies only if that branch was taken |

## Compile

```bash
python -m protoguard compile examples/refund
```

`compile` asks nuScr to validate the protocol. If nuScr rejects it, you see nuScr's own message and
nothing is written. If it is accepted, `compile` also checks that every guard is about a message of
the protocol, and writes `contracts.json`, `guards.json` and the prompts.

Then run the team:

```bash
python -m protoguard run examples/refund --config C5 --model gpt-5.4
```

## What a local contract looks like

This is the Clerk's contract, as it appears in the Clerk's prompt:

```text
state 0 (start): RECV Request(String) from Customer -> state 1
state 1: SEND AskApproval(String) to Approver -> state 2
state 2: RECV Approve(String) from Approver -> state 4
state 2: RECV Reject(String) from Approver -> state 7
state 4: SEND Refunded(String) to Customer -> state 5
state 7: SEND Refused(String) to Customer -> state 8
```

The Clerk cannot tell the customer anything in state 2: no send starts there. This is what the gate
enforces. The same contract is stored in `contracts.json` as a list of states and transitions.

## Let a model draft the protocol

Put the job description in `intent.md`, then:

```bash
python -m protoguard draft my_team --model gpt-5.4 --roles Customer Clerk Approver
```

The model writes a draft. nuScr checks it. If nuScr rejects it, nuScr's message is sent back to the
model, for up to eight rounds (`--rounds`). The accepted protocol is written to `protocol.scr`, or
to `protocol.draft.scr` if a protocol is already there. Without `--roles` the roles are read from
`case.json`.

**Read the result before you use it.** nuScr proves that the protocol cannot get stuck. It does not
know your job. The experiment [Drafting rounds](experiments.md#drafting-rounds) measures how often
an accepted draft keeps the intent.

## Which nuScr

This repository uses the **official nuScr build** (the file `live.bc.js` from
[nuscr.dev](https://nuscr.dev), run by Node.js). Install it once:

```bash
node plugins/stjp-workflows/bin/stjp.js setup
```

If `nuscr.dev` is blocked on your network, download
[the same file from nuScr's repository](https://raw.githubusercontent.com/nuscr/nuscr/gh-pages/live.bc.js)
and add `--from live.bc.js`. The file's SHA-256 is checked in both cases.

The paper validated its protocols with a **research version of nuScr** that has a more general
projection. The official build is stricter in one respect: every branch of a choice must start with
a message **to the same role**. Two things follow:

- The React 18 benchmark protocol is accepted by the research version and by the Scribble tool, and
  rejected by the official build. `python -m protoguard check` therefore skips it. Its contracts are
  stored in the repository, so the benchmark runs as usual. The variant
  [`react18_valid.scr`](../experiments/defective_protocols/protocols/react18_valid.scr), with one
  more message, is accepted by the official build.
- One of the small protocols of Figure 1 needs the same adaptation; see
  [`experiments/figure_protocols/`](../experiments/figure_protocols/).

The SDLC, Finance and AgenticPay protocols are accepted by the official build, and it projects the
same contracts as the ones stored here (`python -m protoguard check`).
