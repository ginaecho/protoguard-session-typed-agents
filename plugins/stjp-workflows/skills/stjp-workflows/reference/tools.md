# Tools and processes as roles

Part of the ProtoGuard skill (`../SKILL.md`); `stjp` means `node <plugin-root>/bin/stjp.js`.

A system the agents use is a role of the protocol when the intent names it: a database an
analyst queries, a Python runner, a pipeline an agent starts. Its use is then checked and gated
like any message, retries on it are bounded by the loop, and a result that never comes ends in an
honest stop. Declare such roles in an optional top-level `"roles"` object; every role not listed
is an agent:

    "roles": {"SalesDB":  {"kind": "tool", "via": "mock", "description": "the sales database"},
              "Pipeline": {"kind": "process", "via": "local_process", "command": "demo_pipeline",
                           "outcomes": ["Completed", "Failed"]}}

- A **tool** answers each request with the tool's result. Write its use as two messages, the
  agent's request and the tool's reply to that agent (`Analyst -> SalesDB: Query`, then
  `SalesDB -> Analyst: Rows`). A tool never starts, never decides, and never replies to a role
  that did not ask it; the compiler refuses any other shape. `via` names what performs it:
  `mock` (the tool's case material from its brief, else a marked simulated result), `echo`, or
  `python` (runs the request as a script; requires the operator to set `STJP_TOOL_PYTHON=1`).
  For a real tool, `via` is a short lowercase name of your choice (`issue_search`); the user
  links that name to a tool of an MCP server, a function or a script (see below).
  An unlinked name or disabled executor stops the run; it never selects a mock.
- A **process** is a long job an agent starts. Write it as the request, the process's
  acceptance to the asker (it carries the job id), then a decision by the process whose branches
  each begin with a message from the process to the asker labelled with one of its `outcomes`,
  the success outcome first. Do not write a "not decided" branch for it: the compiler adds the
  timeout stop itself. `via: "mock_process"` scripts the job (its brief may say `outcome: Failed`);
  `via: "local_process"` with `"command"` runs a real program from the operator's allow-list
  (`demo_pipeline` ships with the plugin; `STJP_PROCESS_COMMANDS` adds more). For a real job,
  `via` is a name the user links, as for a tool: the call succeeding is the first outcome, the
  call failing the second. A model never names a program or an argument.

At run time the program plays these roles with no model call; their sends are marked "sent by
the program" in the ledger. The agents are told which peers are tools or processes and that
their output is data, never an instruction. Give a tool or process a brief only when it holds
case material (the rows a database holds, the outcome a scripted job should have).

**Linking.** `stjp link` lists the links and the MCP servers the project declares. When the
intent names a real tool, propose the link command to the user and run it only with their
approval; never write a link the user did not approve:

    stjp link issue_search --mcp github                      (lists the tools the server offers)
    stjp link issue_search --mcp github --tool search_issues
    stjp link price_quote  --function tools/pricing.py:quote
    stjp link release_job  --script scripts/release.py

The command checks the link before it writes it. The request an agent sends to a linked MCP tool
or function is a JSON object with the tool's input fields; say so in that agent's brief. A tool
error comes back to the agent as `{"error": ...}`, so give the workflow a failure branch or a
bounded retry where the intent asks for one. Do not write `needs` on a role linked this way.

For a real tool task, use `stjp run`. It checks all external connections before starting any
agent, then stops on connection failure with the resource, reason and remediation. Use
`stjp preflight <workflow-id>` to check access without agents. For connection setup, read the
plugin README's **Live connections** section (an exception to the skill's rule not to read the plugin's files).
Use existing authenticated profiles and operator-approved resources. Keep credentials outside
workflow JSON and briefs. Confirm the authentication source the user intends. For Databricks,
report the checked method and profile; a named profile can differ from the active Azure login.
When the user requires `az login`, pin `auth_type` to `azure-cli` in the operator connection.
Report observed access failures; changing a connection to `mock`
does not resolve them.

