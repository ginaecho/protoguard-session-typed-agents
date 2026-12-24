You are given one Python file in this folder, `workflow.py`. It is a controller for a team of agents.
It decides which role may send next and which messages are accepted.

Write the order of messages this controller enforces as ONE Scribble global protocol, in a new file
`protocol.scr` in this folder. Do not improve or repair the design. Write what the code does, including
its mistakes. Do not read or change any other file.

Rules for `protocol.scr`:

- Start with `module workflow;` and `data <java> "java.lang.String" from "rt.jar" as String;`.
- One `global protocol Workflow(role A, role B, ...) { ... }` with every role the controller names.
- A message is `Label(String) from Sender to Receiver;`. Use the labels the controller accepts. If it
  accepts several spellings of one label, use the first one.
- A decision by one role between alternatives is `choice at Role { ... } or { ... }`. The first
  message of every branch must be sent by that role.
- A loop is `rec Name { ... continue Name; ... }`.
- Messages that may arrive in any order (for example several reviewers answering) are written in one
  fixed order.
- Keep exactly the notifications the controller requires. Do not add a message the controller does
  not require, even if a role would need it to know what happened.

Also write `notes.json` in this folder with these fields:

- `translatable`: true if the controller enforces an order of messages that can be written this way,
  false if it does not (for example it accepts any message from any role).
- `reason`: one sentence.
- `reachable_end`: true if, following the controller's own rules, the team can reach the state the
  controller treats as finished; false if some state allows no role to send and is not finished.
- `stuck_state`: if `reachable_end` is false, one sentence naming the state and why nobody can send.
- `left_out`: a list of things the controller checks that the protocol cannot express (payload rules,
  counters and so on).

If `translatable` is false, still write `notes.json`, and do not write `protocol.scr`.
