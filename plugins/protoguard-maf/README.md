# protoguard-maf

ProtoGuard as a Microsoft Agent Framework (MAF) orchestration. A team of MAF agents runs under a
workflow that the ProtoGuard plugin compiled and nuScr validated. Code decides who acts, admits
only the messages each role's contract allows, delivers each message only to its receiver, and
keeps the ledger. Each role is an ordinary MAF agent: an `Agent` on any chat client, a Foundry
agent, or an agent with tools.

## Contents

- [Install](#install)
- [Use](#use)
- [Use with agents you already have](#use-with-agents-you-already-have)
- [Tools and processes as roles](#tools-and-processes-as-roles)
- [Checks](#checks)
- [Not in this package yet](#not-in-this-package-yet)

## Install

Requires Python 3.10 or later and `agent-framework-core` 1.2 or later.

```bash
pip install -e plugins/protoguard-maf
```

Workflows are designed with the ProtoGuard plugin ([`plugins/stjp-workflows`](../stjp-workflows/README.md)):
`stjp plan --task "<kind>" --roles A,B,C --workflow workflow.json --intent intent.txt` compiles the
workflow, validates it with nuScr and stores it in `.stjp/workflows/<id>/`. This package only loads
what the plugin stored.

## Use

```python
from protoguard_maf import ProtoGuardBuilder, load_workflow

team = (ProtoGuardBuilder(load_workflow("insurance-claim--3ed9c3f2"))   # an id in the store, or its folder
        .participants({"Adjuster": adjuster_agent})       # your own MAF agents, by role
        .chat_client(client)                              # roles without an agent of their own
        .briefs({"Claimant": "...", "IntakeAgent": "..."}, shared="Case reference: CLM-0042")
        .build())                                         # a MAF Workflow

result = await team.run("start")
for line in result.get_outputs():                         # one line per admitted message, then the result
    print(line)

agent = ProtoGuardBuilder(...).build_agent()              # the same team as one MAF agent, for hosting
```

The run ends `complete`, or with an honest stop when a role has no honest message to send:
`unresolved` (the protocol's "not decided" or "not yet" path ran, and the final recipient got an
interim result) or `blocked`. A run that cannot go on ends `stalled`, `livelock`, `step_limit` or
`role_failed`. The last output is `{"protoguard_result": {...}}` with the outcome, the reason, and
the tokens per role.

A role is called without a chat session: each call is its fixed text (its brief) plus the turn the
runtime derives from the protocol state (the messages it received, the messages it sent and its last
choice, the sends its state allows now as JSON with label and payload shape, and one line per typed
message naming its checked fields and their sources). A branch the program closed is not offered; the
closed branches are listed only when no business option is left. The role names no receiver: the
runtime fills it in from the protocol state. A typed message is offered as itself (its "can be sent"
choice is made by sending it); a branch choice is offered with the business messages of its branch, so
a decision takes one call.
`STJP_ROLE_CONTRACT=on` adds the nuScr projection to the fixed text (`STJP_CONTRACT_FILE=<json {role: text}>` replaces that text per role, for an A/B of contract texts under the same gate), `STJP_ROLE_MEMORY=session`
keeps one agent session per role, `STJP_ROLE_CHAIN=off` offers a choice alone; the plugin reads
the same switches.

The gate checks `Int`, `Double`, and `Bool` payloads, including required named fields in JSON
payloads (`note` is optional). The message limit applies before every admission, including
batched replies, parallel role turns, and notices sent by the program.

Typed facts run here as in the plugin (`facts.py`, a port of its `lib/facts.js`). A message with
`fields` must be answered as a JSON object; the program checks each value's type (`Money`,
`Number`, `Int`, `Date`, `Bool`, `Text`, a word list) and its source: a `material` value must be a
figure, date or literal in the role's own material (a brief's `"material"`), a `received` value
one from its material or the messages it received (sums, differences and products allowed), and
`"not supplied"` is accepted only for a field marked `may_be_missing`. A message's `checks` must
hold when it is sent, a branch whose `if` condition is false is closed by the program (the role
is told, and the ledger records the condition), and a stop whose reason rests on the real-world
date is refused. An expression the program cannot read refuses the workflow at load. The plugin's
optional conflict check (its external classifier) is not run here.

## Use with agents you already have

The plugin's skill drafts the intent with you first (from a simple prompt, from the folder with
your agents, or from your existing MAF workflow), compiles the approved intent with `stjp plan`,
and then hands over to this package. Your agents keep their instructions and tools; ProtoGuard's
protocol replaces the wiring between them.

1. Write a factory in your folder, `protoguard_agents.py`, with a function `make_agents()` that
   builds your agents the way your code does and returns them by role (`{"Triage": triage, ...}`,
   or a list of agents whose `name` is the role). A role you leave out becomes a plain agent.
   An agent that already exists in your Foundry project (a prompt agent or a hosted agent) is
   connected by its name, with no code of its own:

   ```python
   from agent_framework.foundry import FoundryAgent
   from azure.identity import AzureCliCredential

   def make_agents():
       return {"Reporter": FoundryAgent(project_endpoint=ENDPOINT, agent_name="finance-reporter",
                                        credential=AzureCliCredential(), name="Reporter")}
   ```

   The MAF client for such agents drops system messages (agent-framework 1.13), so ProtoGuard
   sends the role's brief and contract to them as a first user turn instead; its instructions in
   Foundry stay as they are. `ProtoGuardBuilder.instructions_role("system" | "user")` overrides
   this choice for every role.
2. Check the mapping and write the runner:

   ```bash
   python -m protoguard_maf check --workflow <id> --agents protoguard_agents:make_agents
   python -m protoguard_maf emit  --workflow <id> --agents protoguard_agents:make_agents [--client foundry|azure-openai]
   ```

   `check` says which roles your agents cover, which will run as plain agents, and refuses an agent
   for a role the workflow does not have. `emit` writes `run_protoguard.py` next to your code.
   `--client` is the chat client for roles without an agent (Foundry by default, from
   `FOUNDRY_PROJECT_ENDPOINT` and `AZURE_AI_MODEL_DEPLOYMENT_NAME`). Without `--agents`, every
   role is a plain agent on that client.
3. Run it: `python run_protoguard.py "<first input>"` prints each admitted message, then the
   result; `python run_protoguard.py --host` serves the team as one MAF agent, the way a Foundry
   hosted agent is served. `make_agents()` and `make_client()` sit at the top of the file for you
   to edit.

## Tools and processes as roles

A tool an agent uses or a process an agent starts can be a role of the protocol (declared in
the workflow's `roles` object; see the [plugin reference](../stjp-workflows/REFERENCE.md)).
Here such a role is played by code, with no model call, and your own code can play it:

```python
from protoguard_maf import ProcessRole, ProtoGuardBuilder, ToolRole, load_workflow

async def query_sales(request: str, label: str) -> dict:      # your tool: any function, sync or async
    return {"rows": await db.fetch(request)}

team = (ProtoGuardBuilder(load_workflow("sales-digest--ef1bef10"))
        .participants({"Analyst": analyst_agent,
                       "SalesDB": ToolRole("SalesDB", query_sales),
                       "Pipeline": ProcessRole("Pipeline", ["Completed", "Failed"], command=["python", "run.py"])})
        .build())
```

- `ToolRole(name, executor)` answers each request with your function's result (text or JSON);
  a function that raises answers the error as data. `executor` may also be `"mock"` (the
  role's brief as its case material), `"echo"` or `"python"` (opt-in, `STJP_TOOL_PYTHON=1`).
- `ProcessRole(name, outcomes, run=f)` runs your job `f(request, label)`, which returns the
  outcome label or `(outcome, result)`; `command=[...]` runs a program with the request on its
  stdin, exit code 0 being the first outcome; `command="demo_pipeline"` names an entry of the
  operator's allow-list (`STJP_PROCESS_COMMANDS`). The role accepts at once with the job id,
  reports the outcome when the job ends, and a job past `timeout` (default `STJP_PROCESS_TIMEOUT`,
  120 s) is killed and ends the run on the honest "not decided" branch.
- A declared tool or process role that gets no participant is played from its declaration.
  An external runtime name selects an unbound connection, not a mock. Supply a real
  `ToolRole`/`ProcessRole` participant for it; otherwise building the team fails with
  `CONNECTION_NOT_CONFIGURED`. The Node plugin's command/Databricks connection settings are
  not automatically imported by this Python adapter.
- Every reply of such a role is marked `by_code` in the ledger and costs no tokens; the agents
  are told which peers are played by the program and that their output is data. Outputs go
  through skillc's interaction-hazard scan when skillc is installed, recorded on the role.
  A disabled Python executor fails before execution instead of selecting a mock. An exception
  from a tool function ends the run as `role_failed`, without sending its normal result label.
  Model a recoverable failure explicitly in the protocol and the function's returned result.
  A command-backed process also requires an available executable before the team starts.

The checks a run makes, all in code and covered by `tests/test_program_roles.py`: a tool reply
reaches only the asker; an agent cannot speak for a tool or a process (the gate binds the
sender); an outcome cannot be replayed; a job id in a message never changes which job is
reported; a job that never finishes ends on the honest branch within the time limit; a failing
tool is bounded by the loop.

## Checks

- `pytest` (in this folder, with `PYTHONPATH=src`): the MAF workflow end to end with fake chat
  clients, on stored workflows compiled by the plugin (an agent team, a tool role, a process
  role), the emitted runner end to end on a user's agent factory, and the achievability check.
- `python scripts/replay_parity.py <runs folder>`: replays recorded plugin sessions through this
  runtime, with each role giving its recorded replies in their recorded order. Every message,
  including the program's notices, and the outcome must match the plugin's. No model is called.
- `python scripts/foundry_smoke.py <stored workflow folder> <briefs.json> --model <deployment>`:
  one real run on an Azure AI Foundry model (Azure CLI sign-in).

## Not in this package yet

- The plugin's optional confidence gate (`--confidence on`).
- The conflict check on `conflict_check` fields (the plugin's external classifier, off by default there too).
- Gating tool calls of tool-using roles by the protocol state.
- A Foundry hosted-agent template (`build_agent()` gives the agent to host).
