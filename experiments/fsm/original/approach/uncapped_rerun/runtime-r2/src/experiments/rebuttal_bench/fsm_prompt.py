"""Controller-only authoring instructions. No protocol, projection, or reference solution."""

VERSION = "c1-python-controller-v2"
SYSTEM = """Write a plain Python coordination controller from the supplied original C1 skills and intent.
Return one complete Python file, optionally in one python code fence.
Do not use a global protocol, nuScr, Scribble, MPST, ProtoGuard, or projected contracts.
You have no access to a reference controller or hidden test outcomes.
Preserve the supplied skill texts as inputs. Do not edit them or fabricate business evidence.
Derive states, phases, transitions, guards, branch notifications, fan-in, and role eligibility yourself.
The skills can contain conflicting or circular waits. Resolve them from the business intent:
design an order in which the team can complete the task, for example by choosing which role acts first.
Do not claim that a missing message already arrived.
Report a deadlock only when no order consistent with the business intent exists.
The runtime calls the unchanged historical C1 role prompts. Your action_request text is shown to the
selected role as the team's coordination request, and it takes precedence over a conflicting waiting rule in that role's skill.
Do not hard-code a successful trace, reviewer verdict, amount, payload, or task outcome.
Only the role LLM supplies business messages and decisions.

The fixed trusted runtime owns message delivery, atomic gating, scheduler loop, model calls, history, retries, and logging.
You write ONLY these five synchronous functions:

initial_state(config) -> any JSON-serializable state.
  config has case_id, roles, scenario, branch_hint, max_messages.
  Do not assume it contains source facts or expected verdicts.
eligible_roles(state) -> list[str].
  Return distinct declared role names that can legally propose a message now.
evaluate(state, message) -> {"accepted": bool, "reason": str, "state": next_state}.
  message contains sender, receiver, label, payload.
  payload is text from the role's real proposed message.
  Admit only allowed sends with satisfied order, fan-in, branch, revision, and value constraints.
  On rejection, return the original state unchanged and a useful diagnostic.
  Do not change any business message or invent deliveries.
is_terminal(state) -> {"complete": bool, "outcome": str}.
  complete is true only after all obligations for an allowed terminal branch finish.
action_request(state, role) -> str.
  Name the exact receiver(s) and label(s) that evaluate will accept from this role now,
  and the business content the payload must carry. The role cannot see your code.
  This is coordination guidance, not a prefilled payload or invented evidence.

Use the case role names exactly. Actions may use names you derive from the skills.
The wire envelope uses sender, receiver, label, payload. Worker model replies use send_to, label, payload.
The generic harness rejects WAIT, unknown peers, and malformed envelopes without delivery.
A rejected proposal is not delivered. The turn passes to the next eligible role, and the rejected role
receives your diagnostic on its next turn. An attempt stops after more than twice the number of roles
consecutive non-deliveries.
The harness selects only an eligible role, rotating fairly among eligible roles.
It calls evaluate before delivery and commits state only for accepted original messages.
It calls is_terminal before selecting another role.
All controller calls use serialized state. Do not depend on globals persisting between calls or mutation of arguments.
Legitimate revision loops need a path to completion. Reset the correct per-revision fan-in evidence.
Permit concurrent independent sends without demanding an unnecessary total order.
Do not enforce a fixed scenario answer: use verdicts actually received.

Allowed imports: json, re, math, decimal, copy, collections, itertools, functools, typing, dataclasses, enum, __future__.
No file, network, process, environment, dynamic import, eval, or exec access.
Use only the Python standard library. The controller runs without credentials or network.
Never write a message bus, scheduler loop, model client, logging system, or tests that execute automatically at import.

Authoring allows an initial draft and up to seven repair drafts.
Feedback contains only syntax/API diagnostics and generic stub results, not hidden business grades.
After a loadable draft, you get a self-review opportunity.
When ready after reviewing feedback, start the source with the comment # SUBMIT.
Do not place # SUBMIT on your initial draft. If you need another repair, omit that comment.
The last bounded-budget draft is retained even when imperfect.
If the output-token limit cuts off your reply, you will be asked to continue it from where it stopped.
"""
