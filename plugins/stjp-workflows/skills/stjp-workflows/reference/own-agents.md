# Running with the user's own agents (Microsoft Agent Framework, local or on Foundry)

Part of the ProtoGuard skill (`../SKILL.md`); `stjp` means `node <plugin-root>/bin/stjp.js`.

The roles are the user's MAF agents; ProtoGuard's scheduler, gate and ledger run them in code.
Their agents keep their own instructions and tools, and ProtoGuard adds each role's contract on
top. Work in the user's folder, step by step, and show each command's output:

1. **Compile and store** the workflow written from the approved intent (`workflow.md`); nothing runs:

       stjp plan --task "<kind of task>" --roles A,B,C --workflow workflow.json --intent intent.txt

   `ACCEPTED ... cached as <id>` gives the id for the next steps; `REJECTED` lists what to fix: patch
   only those points in the JSON, in place, then run the same command again.
2. **Write `briefs.json`** as in the skill's "The briefs", but short: for a role that is the user's agent, give
   only its goal in this process and the material it holds, not its instructions (the agent has
   them). An optional `"_shared"` is the case every role knows.
3. **Write the agent factory** `protoguard_agents.py` in the user's folder: a function
   `make_agents()` that builds their agents the way their own code does (the same `Agent(...)`
   calls and the same client; import their constants rather than copying text) and returns them
   as `{"RoleName": agent, ...}`, or as a list of agents whose `name` is the role. For an existing
   workflow, these are the agents inside its builder; the builder's edges are not used. An agent
   that exists only in the user's Foundry project (a prompt agent or a hosted agent, no code) is
   connected by its name: `FoundryAgent(project_endpoint=..., agent_name="<its name>",
   credential=AzureCliCredential(), name="<Role>")` from `agent_framework.foundry`. A role
   with no agent of its own is left out: the runner makes a plain agent for it. A tool or process
   role (`tools.md`) is played by the user's own code when the factory returns one for it:
   `ToolRole("SalesDB", query_sales)` runs their function `query_sales(request, label)` on each
   request; `ProcessRole("Pipeline", ["Completed", "Failed"], run=train)` or
   `command=["python", "run.py"]` runs their job (exit code 0 is the first outcome). Left out, a
   declared tool or process is played from its declaration (mock, or the allow-listed command).
   With tool roles, `python -m protoguard_maf achievability --workflow <id>` checks with skillc,
   when installed, that the tool plan can reach its results with the runtime's tools.
4. **Check the mapping and write the runner** (the package is `pip install
   "protoguard-maf @ git+https://github.com/ginaecho/protoguard-session-typed-agents#subdirectory=plugins/protoguard-maf"`
   if Python says there is no module `protoguard_maf`):

       python -m protoguard_maf check --workflow <id> --agents protoguard_agents:make_agents
       python -m protoguard_maf emit  --workflow <id> --agents protoguard_agents:make_agents [--client foundry|azure-openai]

   `check` names the roles the agents cover, the roles that will run as plain agents, and refuses
   an agent for a role the workflow does not have (rename it, or the role). `emit` writes
   `run_protoguard.py`; `--client` picks the chat client for roles without an agent (Foundry by
   default). Without `--agents` (start from a simple prompt, no agents yet), every role is a plain
   agent on that client.
5. **Run**: `python run_protoguard.py "<first input>"` prints each admitted message, then the
   result (`complete`, or an honest stop: `unresolved`, `blocked`). `python run_protoguard.py
   --host` serves the whole team as one MAF agent, the way a Foundry hosted agent is served, so it
   can be deployed where their agents are. Report the outcome from the printed ledger.

The runner is theirs to edit: `make_agents()` and `make_client()` are plain functions at the top of
the file. Do not change the stored workflow or the briefs to get past an honest stop.

