"""Frozen, case-neutral authoring contract for the roundwise nuScr regime."""
from __future__ import annotations

import hashlib


AUTHORING_CONTRACT_VERSION = "nuscr-refn-authoring-contract-v1"

AUTHORING_CONTRACT = """=== SHARED NUSCR/REFN AUTHORING CONTRACT ===
This benchmark accepts one deliberately restricted, case-neutral protocol
language. Apply these rules to drafts, reviews, and revisions alike.

Accepted protocol core:
- A Scribble preamble containing one `module Name;` declaration and zero or
  more `data ... as Sort;` declarations, followed by exactly one
  `global protocol Name(role A, ...) { ... }`.
- Linear `Label(Sort) from Sender to Receiver;` interactions.
- Projectable `choice at Selector { ... } or { ... }` alternatives. From one
  selector output state, the first output in every alternative must be sent by
  that selector to the SAME peer, and those first labels must be distinct.
  Inform every other role before its participant-local behavior diverges.
- Guarded tail recursion only: `rec LOOP { ... continue LOOP; ... }`, with a
  reachable alternative that exits instead of continuing. A `continue` is a
  loopback, not fallthrough.

Do not emit or recommend `par`, `parallel`, `unordered`, `do`, auxiliary
protocols, `interruptible`, `instantiates`, imports, `@use` composition, or
other syntax outside that core. If an explicit concurrency or arbitrary-order
requirement cannot be represented in this restricted core, do not pretend a
chosen sequence satisfies it and do not erase the requirement. Produce the
closest honest supported candidate; independent evaluation may award partial
credit and capability reporting remains separate.

An order that the task leaves unspecified may be chosen. Every explicit
order, authorization-before-action, causal dependency, alternative, and
concurrency/order-independence requirement remains binding.

Optional refinement sidecar:
- If value predicates are needed, put them after exactly one separator line
  `=== REFN ===`. Never emit a refinement block without that separator, never
  emit the separator twice, and preserve one existing separator through review
  and revision. Omit it only when there are no value predicates.
- Payload block:
    [Sender -> Receiver : MessageLabel]
    type: str
    require: len(x) > 10
  `type` is exactly one of `str`, `int`, `float`, `bool`; `x` is the payload.
  Multiple `require:` lines are allowed.
- Value-dependent choice block:
    [choice at DecidingRole]
    when: float(EarlierLabel) > 50000
    require: HighBranchLabel
    over: StandardBranchLabel
  Refer only to labels observable by the deciding role. `over:` is a
  comma-separated list of safe alternatives.
- Predicate expressions use Python literals (`True`, `False`, `None` with
  exact capitalization), comparisons, `and`/`or`/`not`, arithmetic, tuples or
  lists, and conditional expressions. Allowed calls are `len`, `abs`, `min`,
  `max`, `int`, `float`, `str`, `bool`, `isinstance`, `matches`,
  `startswith`, `endswith`, `contains`, and `no_count`; safe string methods
  are `lower`, `upper`, `strip`, `lstrip`, `rstrip`, `startswith`,
  `endswith`, and `replace`. Do not use lowercase `true` or `false`.
- Every sidecar role and message label must occur in the protocol, and the
  sidecar type must match its Scribble payload sort (String->str, Int->int,
  Double->float, Bool->bool).

Compiler diagnostics are shared technical information for every repair and
review method. They are not gold semantic feedback. A reviewer must respect
this same syntax contract and must not offer excluded syntax as an ordinary
fix. Never request or infer hidden annotations, requirement IDs, witnesses,
reference protocols, evaluator scores, judge output, or case-specific known
solutions.
=== END SHARED NUSCR/REFN AUTHORING CONTRACT ==="""

AUTHORING_CONTRACT_SHA256 = hashlib.sha256(
    AUTHORING_CONTRACT.encode("utf-8")
).hexdigest()

