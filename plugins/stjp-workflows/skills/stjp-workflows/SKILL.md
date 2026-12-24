---
name: stjp-workflows
description: ProtoGuard. Run a team of cooperating roles (two or more that pass results to each other, e.g. a business process, a reviewer panel, a research team) under a session-typed workflow - you write the team workflow as JSON, the plugin compiles it to a nuScr-validated protocol in code and stores it for reuse, and a code runtime runs the team - its scheduler decides which role acts, its gate admits only conformant messages, its ledger records and delivers every message. Use when roles must coordinate in a defined order, when the user asks for ProtoGuard, or when the user wants to put a protocol on agents or a Microsoft Agent Framework workflow they already have (then you first draft the intent with them, from a simple prompt or from their code, and run the team with their own agents); also use it to validate the message exchange inside an existing program in any language (Python, C#, TypeScript, ...) and rewrite the code file to the validated version (reference/code.md); skip for a single subagent or independent subagents that never exchange results.
license: MIT
---

# ProtoGuard workflows for agent teams

`stjp` means `node <plugin-root>/bin/stjp.js` (`bin/` is two folders up from this file; the
skill's base directory is given when it loads). Run it from the project root. The usual case is on
this page: do not read the plugin's code, do not run `stjp help`, and do not run `stjp setup` unless
a command says nuScr is not installed. Read a file in `reference/` (next to this file) only when
its case applies:
- `reference/workflow.md`: how to write `workflow.json`. Read it when `stjp run` says CACHE MISS
  or that a stored workflow is not used, and before you write a workflow; its section 1c is the
  checklist for a first draft that is accepted and faithful.
- `reference/intent.md`: the user gave less than the whole process (a short prompt, "put
  ProtoGuard on my agents", an existing agent folder or Microsoft Agent Framework workflow). The
  protocol is compiled from an intent the user approved, so draft it with them first.
- `reference/tools.md`: a tool (a database, a script runner) or a long-running process is a role.
- `reference/own-agents.md`: the team runs with the user's own agents, locally or on Foundry.
- `reference/other.md`: roles that need tools of their own; a hand-written nuScr protocol.
- `reference/code.md`: the user wants the interaction inside a program checked or fixed (how its agents,
  services or executors message each other, in Python, C#, TypeScript or any language) and the code file
  changed to the validated version. No team is run in that case; follow that file instead of this page.

## Run first: a stored workflow may fit

When the process, its rules, its roles and the case material are given in full, save the intent
and business rules as given in `intent.txt` (not these instructions, not the case material), write
`briefs.json` (below) with your file-writing tool, and run, before you write any workflow:

    stjp run --task "<kind of task>" --roles A,B,C --intent intent.txt --briefs briefs.json --workflow workflow.json --model <the model you are running on>

Run it first even when you are asked to write the workflow to a file before the team starts: name
that file in `--workflow`. Write a workflow yourself only after a CACHE MISS, or when a stored one
does not fit this case.

- `STORED WORKFLOWS <ids>`: two or more workflows designed on other cases fit this intent and these
  briefs. Nothing ran. Read their steps and each designer's reading of what the intent leaves open, and
  check them against the case material you hold: which one handles this case the way the material
  needs (each item one by one, or a total; every party the material names)? Run the same
  command with `--use <id>` of that one: the plugin writes it to `workflow.json` and the team
  runs on it; prefer the one that has run most. Only if none handles something this
  case's material holds, write `workflow.json` yourself (`reference/workflow.md`) and run the
  same command with `--replace "<what in this material it does not handle>"`. A design that
  handles the case differently but correctly fits.
  When the material gives two values for one fact, stopping is the correct result. Keep that
  fact as one field and report the conflict; never redesign or use `--replace` to avoid that stop.
- `CACHE HIT`: one stored workflow fits (or you chose one with `--use`); the team runs now: see
  "After the run". Do not change the JSON.
- `CACHE MISS`, or a stored workflow "is not used" (with the reasons): read `reference/workflow.md`,
  write `workflow.json` and run the same command again.
- `REJECTED: the workflow has problems`: nothing ran. Patch only the listed points: edit them in
  place in `workflow.json` (the Edit tool, one point at a time); do not rewrite or re-read the whole
  file, and change nothing the list does not name. Then run the same command again.
- `ACCEPTED by the ProtoGuard checker and cached as <id>`: the workflow is stored and the team runs on it now.


## The briefs, and after the run

Write `briefs.json`: one object per role with the case material the user gave that role, copied word
for word, and nothing else: `{"material": "..."}` (`"material": ""` for a role the user gave none).
Add `"goal"` and `"rules"` only when the user gave that role instructions of its own; do not write
goals or rules yourself. The program gives each role its part of the checked protocol (what it
receives and sends) and the sentences of the intent that concern it, and nothing more, so a role
does not learn what is not its business (a supplier does not read the buyer's budget limit). Never
write figures, prices or dates the user did not give: the program checks reported values against
the material. An optional `"_shared"` holds only what every role may know, such as the case
reference; `stjp run` refuses a `"_shared"` that repeats a sentence of the intent.

**After the run.** The runtime is code: it asks only roles that may send, admits only messages the
protocol allows, and records and delivers every message. Do not launch subagents for the roles and
do not relay messages. The command prints the outcome, every message in order as `#n Sender ->
Receiver : Label(short content)`, and the last message in full: that is the record of the run;
report from it. Read the full ledger (`.stjp/runs/<run>.md`) only when you need another message's
whole text. A result is final (`COMPLETE`, `UNRESOLVED`, `BLOCKED`, `UNDECIDED`):
`stjp run` refuses a second run of the same workflow in this project. Add `--again "<what changed>"`
only when you were given new facts; the reason is recorded.

A role that has no honest message to send (the facts conflict, something it must confirm has
not happened) stops the run instead of guessing. The run then ends `UNRESOLVED` (the other roles
were told) or `BLOCKED`, with the role and its reason. Report that as the result: the decision is
open, and why. Do not add facts you were not given and do not change the briefs to get past it.

Optional: `--confidence on` makes a role that stays unsure end the run `UNDECIDED`; report that
decision as open, with the role, the options and the scores.
