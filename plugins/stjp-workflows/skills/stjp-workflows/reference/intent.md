# Drafting the intent with the user

Part of the ProtoGuard skill (`../SKILL.md`); `stjp` means `node <plugin-root>/bin/stjp.js`.

When the user gives the process, its rules, its roles and the case material in full, that is the
agreed intent: go to the skill's "Run first". When they give less than that (a short prompt, "put ProtoGuard on
my agents", "use ProtoGuard on this workflow"), start here. The protocol is compiled from text the
user has approved, never from your own reading alone, so a misreading is caught here and not at
runtime.

**Ask one question with three options**, and nothing else yet:

    How do you want to start?
      1. Start from a simple prompt: tell me in a sentence or two what the team should do.
      2. Work on existing agents: I read the folder with your agents and draft how they work together.
      3. Work on an existing workflow: I read the folder with your Microsoft Agent Framework workflow.

When you cannot ask (a non-interactive run, no way to put a question to the user), do not invent
the answer: write the draft intent with its open points as your reply, say that it is unapproved,
and stop. Never make up a limit, an amount, a date or a rule the user did not give.

For 2 and 3, ask for the folder, then read its files yourself: the code that builds each agent
(its `name`, instructions, description, tools), the wiring between them (`WorkflowBuilder` edges,
chains, fan-out, an orchestration builder, or none), and any prompt or description files. Read
only; at this stage run no command and no `stjp`. Do not change the user's files.

**Draft the intent** in plain sentences, in this order:

1. *Purpose*: what the team produces, in one or two sentences.
2. *Roles*: one per participant, named as the participant is named (PascalCase; keep the user's
   names). Include tools that answer requests and processes that accept jobs and report outcomes
   (`tools.md`). From a prompt, name the participants the task needs.
3. *Flow*: who sends what to whom, in what order; where someone decides, what the options are;
   what repeats, and how many times at most; who receives the result at the end.
4. *Rules*: every must, only, never, before, after, no ... without that the prompt, instructions
   or wiring state, quoted word for word, each with where it came from (which agent's instructions).
4a. *Information*: for every role that checks, reviews, tests or decides, what it works from (a plan,
   a policy, an order record, a checklist) and which message brings it to that role. Say it as a
   message of the flow ("the Coder sends the code to the Tester, with the plan"): a role knows only
   what it receives, so what it works from must reach it.
5. *Open points*: only what the protocol needs and the source does not say (an order between two
   agents, who gets the result, what happens when a check fails or a fact is missing, and what a
   rule applies to when the source does not say: each item or the total, each line or the whole
   order, each claim or the case). At most three at a time; stop asking when the flow is complete.
   Write each answer into the intent, in the user's words, so the workflow is built on it and
   whoever reuses the workflow reads it there.

Show the draft and ask: "Does this match how your agents should run? Change anything that is
wrong." The full draft goes in the text the user reads (when you ask through a question tool,
inside the question itself), never only in your notes to yourself. Revise until the user says it
is right. Then save the approved text, word for word, as
`intent.txt`: that file is what the compiler checks the workflow against. Last, ask where the
team should run: here, now (the skill's "Run first"), or with the user's own agents, locally or hosted
on Foundry (`own-agents.md`). With existing agents or an existing workflow the answer is
`own-agents.md`: their agents stay as they are, and ProtoGuard's protocol replaces their wiring.

