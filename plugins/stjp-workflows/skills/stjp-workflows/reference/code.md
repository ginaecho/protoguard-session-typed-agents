# Validate the interaction of a program and change it to the validated version

Use this when the user asks to check, validate or fix how the agents, services, actors or executors of a
program talk to each other (Python, C#, TypeScript, Java or any other language), or asks for ProtoGuard on
a code file. You read the code and write the edits. `stjp` does every check in code and changes the
user's file only after all checks hold and the user agreed. Work on one file: the one that holds the
sends and receives. Do not edit that file yourself at any step.

The five steps: read, check and repair, rewrite, check again, show and apply.

## 1. Read: write `reading.json`

Read the file and report ONLY its interaction: the messages participants send to each other, in the
order the code makes them happen, who decides between alternatives, and what repeats. Leave out
everything else: computation, logging, storage, HTTP calls to outside services, helper functions,
configuration, tests. Do not invent a message the code does not send, and do not leave out one it sends.

    {"language": "Python",
     "workflow": {"workflow_name": "OrderApproval", "steps": [
       {"message": {"from": "Intake", "to": "Reviewer", "label": "ReviewRequest", "line": 45}},
       {"decision": {"by": "Reviewer", "branches": [
         {"when": "the order is within the limit", "steps": [
           {"message": {"from": "Reviewer", "to": "Fulfilment", "label": "ShipOrder", "line": 53}}]},
         {"when": "the order is over the limit", "end": true, "steps": [
           {"message": {"from": "Reviewer", "to": "Intake", "label": "OrderRejected", "line": 55}}]}]}},
       {"loop": {"name": "Redraft", "steps": [
         {"message": {"from": "Critic", "to": "Drafter", "label": "Redraft", "line": 73}},
         {"repeat": "Redraft"}]}}]}}

- A role is a participant in the code (a class, an agent, an executor, a queue consumer); name it as the
  code does. A label is the code's own name for the message (its type, topic or string), written as one
  word in CamelCase.
- `"line"` is the number of the line whose call sends the message. Every line that sends a message
  between participants is one message step. A message sent to several receivers is one step per receiver.
- A decision belongs to the role whose code takes it (`by`), and every branch starts with a message that
  role sends. `"end": true` on a branch means the whole process ends there; it is a property of the
  branch, never a step.
- A loop is named; `{"repeat": "<name>"}` as the last step of a branch goes round again. Add `"max"` to
  the loop only when the code has a fixed limit. A step that happens once before the repetition starts
  (a first draft that is then reviewed again and again) is written before the loop, not inside it.
- A branch holds every message that follows on that path, not only its first one.

## 2. Check and repair

    stjp code-check --file <code file> --reading reading.json

The first line says `MATCHED` or `NOT MATCHED` (your reading against the code); the verdict follows it.

- `NOT MATCHED`: your reading does not fit the code line by line; the table shows which message or which
  sending line. Read the code again, correct `reading.json`, run again.
- `ACCEPTED as written`: the interaction is sound. Nothing to change; tell the user and stop.
- `REJECTED`: the checker has no repair. Report it to the user as the result and stop.
- `REPAIRED`: the output lists the branch notice messages to add, one line per receiver (the same
  notice often goes to several roles), and the accepted workflow. Go on with step 3.

## 3. Rewrite: write `edits.json`

A branch notice is a short message in which the deciding role tells another role which branch it chose.
Make the code send and receive exactly the listed notices, in its own language, with the constructs the
file already uses:

- Where the deciding role takes that branch it sends the notice first, before its other messages of that
  branch, with the same call the code already uses to send, each notice on a line of its own.
- The receiving role accepts the notice where it waits for its next message and goes on with the work of
  that branch; on a branch where the accepted workflow ends for it, it stops waiting (returns). A role
  that receives a notice and then another message of that branch receives twice. In a framework with
  typed messages or handlers, add the notice as a message type and a handler of the receiving role, in
  the style of the file. A notice needs no content.
- The tool checks the sends, not the receives: that every role takes its notice off its queue and then
  does the right thing is your work. Follow the accepted workflow role by role and check each one.
- Leave every existing sending line exactly as it is. Add no other send. Do not reformat, rename,
  reorder or "improve" anything else.

Give the edits as line numbers of the original file (the numbered copy named in the output of step 2):

    {"edits": [
      {"insert_before": 54, "text": "        await bus.send(\"Reviewer\", \"Intake\", \"ReviewerChoseShipOrder\")"},
      {"replace": [60, 61], "text": "the new text for lines 60 to 61, with its indentation"}]}

`insert_before: N` puts the text before line N (last line + 1 appends); `replace: [N, M]` replaces
lines N to M. Text may hold several lines. Edits must not overlap. Then:

    stjp code-rewrite --file <code file> --edits edits.json

`REFUSED` names what is wrong (an original send changed, a send that is no notice, a notice not sent);
correct `edits.json` and run again. `REWRITE CHECKED` means the rewritten copy is ready to be read back.

## 4. Check again: a second reading

The output of step 3 names a task file. Start a fresh subagent, give it only the text of that file and
nothing else, and let it write the second reading. It must not see your reading, the accepted workflow or
this conversation: that is what makes the second reading a check. Only when the host cannot start a
subagent, read the rewritten copy yourself as if for the first time. Then:

    stjp code-confirm --file <code file> --reading <the second reading>

`NOT VERIFIED` says how the two differ; correct `edits.json` and go back to step 3. After three failed
rewrites stop and tell the user that no validated code could be produced, and why.

## 5. Show and apply

`VERIFIED` prints the change. Show it to the user and ask whether to apply it. Only after the user
agrees:

    stjp code-confirm --file <code file> --write

Then tell the user what was checked: the ProtoGuard checker verified the workflow; code checked which
messages exist, where they are sent, and that only the notices were added; the order of the messages and
their branches rest on two readings of the code; how each role receives a notice was not checked by code
and the code was not compiled or run, so build it and run every branch once. Offer to do that.
