# Plugin reference

How the plugin works in detail. Start with the [README](README.md).

## Contents

- [What a role reads](#what-a-role-reads)
- [Tools and processes as roles](#tools-and-processes-as-roles)
  - [Linking a role to a real tool or process](#linking-a-role-to-a-real-tool-or-process)
  - [Live connections](#live-connections)
- [How a run looks](#how-a-run-looks)
  - [The gate, the retries and where a run goes back to](#the-gate-the-retries-and-where-a-run-goes-back-to)
- [The intent check (`--intent`)](#the-intent-check---intent)
- [Typed facts (fields, sources, conditions, conflict check)](#typed-facts-fields-sources-conditions-conflict-check)
- [Validate the interaction of existing code (any language)](#validate-the-interaction-of-existing-code-any-language)
- [A result is final](#a-result-is-final)
- [Optional: the confidence gate](#optional-the-confidence-gate)

## What a role reads

A role is called only when the scheduler says it may send. Each call carries two texts, and nothing
else: its fixed text, which is its brief (its goal, its rules, the material only it holds), and the
turn, which the runtime derives from the protocol state. The turn lists the messages the role has
received since its last turn (another role's branch decision as one short line); its retained facts,
which are the rest of the messages it has sent and received in this run, numbered in order, one line
per distinct text (a text sent or received more than once is listed once, with every number); when it has just chosen a branch, that choice with its reason; then the sends its local state allows now, each as the JSON to
answer with its label and, for a typed message, the
payload shape and one line naming the checked fields and where each value may come from.
Fields with identical source and missing-value rules share that rule text; their types and checks stay
unchanged. A branch the program has closed (its condition is false) is simply not offered; the closed branches are listed, with
their conditions, only when no business option is left, so the role sees why only the honest option
is open. The role does not name a receiver: the protocol state fixes where a label goes and the
runtime fills it in (the turn shows it only when the same label may go to two peers, and never for a
choice). A typed message is offered as itself: its "can be sent" choice is made by sending it. A
branch choice is offered together with the business messages of that branch, so a decision and its
message take one call. The role
does not read its local contract (the nuScr projection) by default, since the turn already says
what the state allows (`STJP_ROLE_CONTRACT=on` adds it), and it keeps no chat session: no earlier
turn is resent (`STJP_ROLE_MEMORY=session` keeps one session per role; `STJP_ROLE_CHAIN=off`
offers a choice alone). The gate, the scheduler and the typed checks are code and read none of
this; the text only tells the role what they will accept.

## Tools and processes as roles

In multiparty session types a role is any participant that sends and receives; nothing says it
must be a model. So a tool an agent uses (a database, a Python runner, an API) and a process an
agent starts (a pipeline run, a batch job) can be roles of the protocol. The agent's request is
one message and the tool's reply another; nuScr checks them like any message, the gate admits
the use only at the legal point, loop bounds cap retries on a failing tool, and a result that
never comes ends in an honest stop. The workflow JSON declares them in an optional `roles`
object:

```json
"roles": {"SalesDB":  {"kind": "tool", "via": "mock"},
          "Pipeline": {"kind": "process", "via": "local_process", "command": "demo_pipeline",
                       "outcomes": ["Completed", "Failed"]}}
```

The compiler checks the shapes before nuScr runs: a tool never starts, never decides and only
replies to the role that asked it; a process accepts a request at once, then holds one decision
whose branches each open with one of its outcomes to the asker, and gets no hand-written
"not decided" branch, because that branch is the code's timeout stop. At run time
`lib/program-roles.js` plays such a role with no model call, and the ledger marks its messages
as sent by the program. Executors: `mock` (the role's case material from its brief, else a
marked simulated result), `echo`, `python` (an isolated interpreter, only with
`STJP_TOOL_PYTHON=1`), `mock_process` (a scripted job), and `local_process` (a real OS
process from the operator's allow-list: the shipped `lib/processes/demo_pipeline.js` plus
`STJP_PROCESS_COMMANDS`, a JSON object of name to argv; `STJP_PROCESS_TIMEOUT` seconds, default
120). A model names an entry; it never supplies a program or an argument. Agents are told which
peers the program plays and that their output is data, never an instruction. To use a real
tool or process (an MCP server, your own function or script, a database), link it as below. A
disabled Python executor stops before any agent starts instead of falling back to a mock.
The runtime also checks that an approved local process executable is available before starting
agents. This does not prove that the job will succeed; its actual exit status selects its outcome.
Built-in Python and local-process executors cannot confirm account or remote-resource access.
If `needs` requires such access, startup fails instead of treating an installed executable as
permission. Use a connection with an actual access probe for those requirements.

### Linking a role to a real tool or process

A workflow gives each tool or process role a name in `via`. A **link** says what that name is in
your project: a tool of an MCP server, a script, or a function you already have. You make the
link once, with one command, and every workflow that uses the name runs the real thing.

```json
"roles": {"Issues":  {"kind": "tool", "via": "issue_search"},
          "Release": {"kind": "process", "via": "release_job", "outcomes": ["Completed", "Failed"]}}
```

```bash
stjp link                                        # the links you have, and the MCP servers this project declares
stjp link issue_search --mcp github              # asks the server and lists the tools it offers
stjp link issue_search --mcp github --tool search_issues
stjp link price_quote  --function tools/pricing.py:quote
stjp link release_job  --script scripts/release.py
```

Each command checks the link at once (the server answers and offers the tool, the file exists
and has the function) and writes it only if the check passes. `stjp preflight <workflow-id>`
checks every link of a workflow again without starting an agent, and `stjp run` does the same
before the first agent call.

| Link to | What you give | The request the agent sends | The reply |
|---|---|---|---|
| A tool of an MCP server | `--mcp <server> --tool <tool>`. The server is one the project already declares in `.mcp.json` or `.vscode/mcp.json`, or an `http(s)` address | A JSON object with the tool's input fields. Plain text is accepted when the tool has one input field | The tool's result |
| A function | `--function <file>:<name>`, a `.py`, `.js`, `.cjs` or `.mjs` file | The function's argument. A JSON object whose keys fit the parameters of a Python function is passed as keyword arguments | The value the function returns |
| A script | `--script <file>` | Given to the script on standard input | What the script prints |

The links are stored in `.stjp/connections.json` (or the file `STJP_CONNECTIONS_FILE` names).
You can also write them by hand:

```json
{
  "issue_search": {"type": "mcp", "server": "github", "tool": "search_issues"},
  "stock":        {"type": "mcp", "url": "https://tools.example.com/mcp", "tool": "lookup",
                   "headers": {"Authorization": "Bearer ${STOCK_TOKEN}"}},
  "tickets":      {"type": "mcp", "command": ["node", "servers/tickets.js"],
                   "tools": {"Open": "create_ticket", "Find": "search_tickets"}},
  "price_quote":  {"type": "function", "path": "tools/pricing.py", "function": "quote"},
  "release_job":  {"type": "script", "path": "scripts/release.py", "timeout_seconds": 600}
}
```

- **One role, several tools.** `"tools"` maps a request label of the workflow to a tool of the
  server. With `"tool"`, every request of the role goes to that one tool.
- **Secrets stay out of the file.** Write `${NAME}` in a header or in a server's `env`; the value
  is read from the environment of the run. A missing variable stops the run before any agent starts.
- **A role can only use what is linked.** The workflow, and the model that wrote it, give a name.
  They cannot choose a server, a tool, a file or an argument that you did not link.
- **Your code runs as your code.** A linked script or function runs with the environment of the
  run, from the project folder. `STJP_PYTHON` names the Python to use; `"interpreter"` (a list)
  sets the program for a script of another kind.

**When the call fails.** A tool that reports an error, a function that raises, or a script that
exits with an error gives the asking agent `{"error": ...}` as data, so the workflow's own retry
loop or failure branch handles it. A refused login or permission, or a server that stops
answering, stops the run and is recorded in the ledger; it is never delivered as a result.

**A linked process.** A process role is one call through its link. The call succeeding is the
first outcome of the role and the call failing is the second. A result that names an outcome
itself, `{"outcome": "Failed"}`, selects that one. A call that does not finish within
`STJP_PROCESS_TIMEOUT` seconds (default 120) ends on the honest stop.

**What a link does not prove.** The check proves that the tool, file or function is there. It
does not prove what the tool may reach behind it, so a role that lists `needs` cannot use these
three link types; use the Databricks connection or a `command` connection below, whose checks
probe the access.

### Live connections

The workflow names a tool; the operator binds it separately. For example:

```json
{"roles":{"Database":{"kind":"tool","via":"databricks","needs":["network","account","read"]}}}
```

Put its non-secret settings in the run project's `.stjp/connections.json`, or set
`STJP_CONNECTIONS_FILE` to a local configuration file:

```json
{
  "databricks": {
    "type": "databricks",
    "host": "https://adb-1234567890123456.7.azuredatabricks.net",
    "profile": "reporting",
    "warehouse_id": "0123456789abcdef",
    "tables": ["hive_metastore.reporting.usage"],
    "profile_columns": {
      "hive_metastore.reporting.usage": ["duration_seconds", "date"]
    }
  }
}
```

Use Databricks CLI 0.205+ with an existing authenticated named profile. The connector verifies
that the profile belongs to this workspace and executes `SELECT * ... LIMIT 0` plus a bounded
`SELECT 1 ... LIMIT 1` read probe for **every** approved table. The probe returns only a constant,
not a business record. This checks SQL compute/table reads, not just credentials or metadata.
The named profile can use a different identity from the active Azure CLI account. A repository
folder does not isolate either login. Set `"auth_type": "azure-cli"` in the connection when
the active `az login` must supply authentication. The connector pins that method, verifies
the CLI's actual method and host, and records the method and profile in its readiness report.
Without `auth_type`, the configured Databricks CLI authentication applies. Neither mode
changes logins or grants permissions, and protocol validation does not prove account access.
A statement may start the selected warehouse and incur normal compute charges. Preflight has
no data-write or job-submission operation. Keep local connection settings and credentials out
of source control.

After `stjp plan`, use `stjp preflight <workflow-id>` to check access alone. `stjp run` always
checks again before starting any agent. Manual `stjp start` is refused for connected tools.
Missing bindings, authentication failures, permission denials, unavailable declared capabilities,
and malformed connector replies stop with a nonzero command exit code and a diagnostic in the
session ledger. A permission loss during execution also stops the run, rather than delivering
an error under a successful tool-result label. No preflight guarantees future permission or
resource availability.

Databricks request payloads are JSON:

```json
{"operation":"describe","table":"hive_metastore.reporting.usage"}
```

`describe` returns the verified schema. `profile` returns an exact row count at its query time
and aggregates over an unordered sample of at most 1000 rows. Only explicitly approved
`profile_columns` are aggregated (at most 16 numeric/date columns per table); omitted means
no column metrics. The reply identifies this sampling scope. No patient/customer rows are
returned. Raw SQL, additional operations, unapproved tables, and truncated results are refused.
Multiple queries and tables do not share an atomic snapshot.

For other tools, bind `"type":"command"` with operator-owned `command` and `preflight` argv
arrays. Commands run without a shell. The read-only preflight must return
`{"ok":true,"capabilities":["read"]}` with the capabilities actually checked. Execution receives
`{"role":"Database","label":"Query","payload":"..."}` on stdin and must return
`{"ok":true,"result":...}`. To deny access, return
`{"ok":false,"code":"ACCESS_DENIED","reason":"...","remediation":"..."}`. Workflow authors cannot
choose executable paths or arguments. The operator must keep preflight read-only and implement
the tool's input, access and effect restrictions.

Explicit `mock`, `echo`, and `mock_process` remain available for simulations. Unknown runtime
names no longer implicitly select them. Cached JSON declarations are re-read so old implicit
mock bindings cannot bypass connection checks. A process role can be linked to an MCP tool, a
function or a script; a Databricks or `command` connection cannot run a process and is refused
for one. Links and connections run in the Node plugin; the Python package binds roles in its own
way. SkillC's optional declared-capability analysis and nuScr static validation do not
replace authenticated preflight or runtime verification.

## How a run looks

```text
stjp run --task "insurance claim" --roles Claimant,IntakeAgent,Adjuster --workflow workflow.json \
         --briefs briefs.json --model claude-opus-5.5 --intent intent.txt
  ACCEPTED by the ProtoGuard checker and cached as insurance-claim--3ed9c3f2; the team runs on it now.
  The intent's 6 rule-like sentence(s) are all accounted for in "rules" / "not_rules".
  RUN insurance-claim-20261006...: COMPLETE; 9 messages admitted, 0 rejected by the gate; 9 role calls.
  #1 Claimant -> IntakeAgent : FileClaim(...)
  ...
```

One command looks the workflow up, and on a miss compiles, validates and stores
`workflow.json`, then runs the team. `CACHE HIT` runs the stored workflow as it is;
`REJECTED` lists what to fix in the JSON, and nothing runs until the same command is given
again. `briefs.json` holds one brief per role (its goal, rules and the material only it
holds) and an optional `"_shared"`. The full ledger is written to `.stjp/runs/<session>.md`.
`stjp plan --workflow` compiles and stores without running. `stjp help` lists every command.

### The gate, the retries and where a run goes back to

- **The gate.** A message a role sends that the protocol does not allow now (a wrong label or receiver, a closed
  branch, a typed field whose value is not in the role's facts, a failed check) is not delivered. The same role is
  asked again, told why. After 4 tries (`MAX_RETRIES` 3) the scheduler ends the role's turn and takes the protocol's
  own honest move for it (its "not decided" or "not yet"); where the role has none, the run fails (`role_failed`).
- **The labels.** A role answers by choosing a label: a typed message (`ReportNumber` with `{"value": {"type":
  "Int"}}`), or an honest one the compiler adds: `<Label>NotYet` (no evidence for it yet), `NotDecided` (cannot
  decide), or `{"blocked": "<reason>"}`. Every decision gets "not decided"; a message gets "not yet" when it is
  `can_fail` or carries facts from the sender's material. `"honest_moves": "all"` in the workflow (or
  `STJP_HONEST_MOVES=all`) gives every message a role sends after receiving something its "not yet" too, so the
  labels cover what the role may honestly answer, not only the expected one.
- **Where the label sends the run.** A "not decided" or "not yet" at a role that was fed by another goes back to
  that role: the program asks it to send its message again (`<Label>Rechecked`), then asks the first role again; at
  most `redo` rounds (default 2), then the process stops honestly and the final recipient gets the interim result.
  A rejected message goes back to the same role.
- **A stop at a forced send is questioned once.** A role whose only allowed move is one message (nothing to decide) and
  that answers `{"blocked": ...}` would end the process before anyone is told. The first such stop is refused with that
  reason, and the role is asked to send its facts as it holds them, naming what conflicts or is missing, so the role
  that receives them decides. A second stop is accepted. At a decision, a stop is taken at once, as before.
- **A stored workflow must fit the case material.** On `stjp run` with `--briefs`, a stored workflow is reused only when
  every field its messages fill from a sender's material is named in that sender's material (a word of the field's name,
  generic words such as "amount" aside). A workflow drafted for another scenario (a `settlement_amount` the new customer
  does not hold) is not used; the run compiles the workflow given with `--workflow` instead, and says why.
- **Every role holds what it works from.** A role knows only the messages it receives. When the intent or a role's
  brief says a role checks, reviews or decides against something another role wrote ("the Tester checks the code
  against the plan", "every case in the plan is handled"), the compiler requires that role to hold it on every path
  before it sends: it must have received that message, or a message that `"carries"` it. Hearing of it through a
  message written from it is not enough (the "heard of" order of the rules is). A message with `"carries": ["Plan"]`
  gets the Plan its sender holds attached by the program, word for word, so no role copies it; `["Code"]` attaches the
  newest code, a fix included. A workflow that misses one is refused with the role, the messages and an example path;
  `"not_needs"` sets a need aside with its reason. Stored workflows are checked the same way against the intent and the
  briefs of the run. `lib/needs.js`, `tests/needs.test.js`. Found in the Claude Code coding benchmark, where the Tester
  and the Reviewer of 24 of 30 runs never saw the plan.
- **Least knowledge: each role knows its part, from the checked protocol.** When the workflow is compiled, the
  plugin works out what each role knows (`lib/knowledge.js`, stored in the analysis): the messages it receives and
  sends, with what each carries, the sentences of the intent that concern it (they name the role, or a message it
  sends or receives, or a rule the role's messages carry out), and the values it decides itself. The host gives each
  role only the material the user gave it; `"_shared"` holds only what every role may know (the case reference), and
  `stjp run` refuses a `"_shared"` that repeats a sentence of the intent. Before, the host put every business rule in
  `"_shared"`, so in the long-case benchmark the suppliers read the buyer's budget limit.
- **A stored design is checked against the case before it runs.** One stored design that fits the intent and the
  briefs runs at once. When two or more fit, `stjp run` shows them (the most used first): each message, the values
  and where they come from, each decision, each loop, and the designer's reading of what the intent leaves open
  (`"assumptions"`). The host runs one with `--use <id>`, or designs its own with `--replace "<what in this case's
  material it does not handle>"`; another design for the same intent is stored beside the first, with that reason.
  Before, a design made on a case with one revenue total was reused on cases that list entries to classify one by
  one. Showing a single fitting design first cost the host about 40k tokens per reuse and changed no result
  (Copilot and Claude Code benchmarks, 2026-10-26).
- **A fact a decision rests on is a typed field.** When a role's material holds dates or money amounts, some message it
  sends must carry a field of that type from its material with a conflict check, with no exception: a role that judges
  decides on every fact it receives. A field names the fact, not the document stating it: static validation refuses
  English provenance qualifiers in `conflict_check` and duplicate same-type fact descriptions in one message.
  Cached designs pass current static validation too. Then a role whose material gives two values for a fact says so instead of passing the conflict on. Before,
  a claim sent without a date field let two conflicting incident dates reach the fraud screening, and the claim was
  denied instead of held open.
- **A decision rests on the facts the process has.** Every role is told that the facts of the process are its messages
  and its material: a fact no role holds is not missing and is no reason to wait, stop or attach a condition; a fact is
  missing only when a message should carry it and does not. When received facts disagree on a decision's basis and no
  received message settles them, choose "not decided", name the disagreement, and leave it open. A stop on conflicting
  material is correct, not a reason to redesign or use `--replace`.
- **A label a rule cites must be declared when it costs a redo.** A label a rule names (its `enforced_by`, or its
  condition, `after` / `before`) counts as an outcome by default, so the role that decides on it can never ask for it
  again and stops at once. When that happens, `stjp plan` / `stjp run` ask the workflow to say which it is:
  `"outcomes"` (sending it again would act twice) or `"not_outcomes"` with the reason (information, such as a quote or
  findings, that may be asked for again).
- **Run first.** `stjp run --task ... --roles ... --intent ... --briefs ... --workflow workflow.json` with a
  `workflow.json` not written yet: when a stored workflow fits, the plugin writes it there and the team runs; otherwise
  it says CACHE MISS and the host writes the workflow. The skill tells the host to run first, so a run that reuses a
  workflow does not draft one.
- **The report.** `run.failure` says where a run that did not complete stopped: the role, the step, its state, the
  cause, and for a failed role the gate's last reason; `run.routes` lists every hand-back (from, to, label, step,
  why); `run.rejections` counts what the gate refused. `tests/gate-route.test.js` shows each case.

## The intent check (`--intent`)

With `--intent <file>` (on `stjp run` and `stjp plan`), code picks out the rule-like sentences of the intent: those with must, shall, only,
never, always, before, after, until, unless, needs, required, at least / at most, no ...
without, within <n>, is final, and the like; a sentence with several such clauses is split
into them. Each must be accounted for in the workflow JSON: quoted in a rule's `"rule"`, or
listed in `"not_rules": [{"text": "<sentence>", "reason": "<why it is not a message-order
rule>"}]`. `stjp sentences --intent <file>` lists them, numbered, before the workflow is
written (writing the first workflow with that list in view is what removes most first-attempt
refusals). Matching is tolerant of small words only (words compared without case,
punctuation and small words): one entry must have at least 85% of the sentence's words and keep
its negation, modal and order words (not, never, must, need, only, may, before, after, ...).
Quoted entries ignore a list marker and a parenthesized source after the closing quote, just
as the intent's quoted rules do. Each entry still quotes one sentence (or its clauses), so
pasting several sentences or the whole intent into one entry does not count. A sentence left
out rejects the workflow, listed by number with
how to fix it. A stored workflow keeps the intent it was made for: its numbers (thousands
separators dropped) and its rule-like sentences. It is a hit only when its JSON accounts for
the new intent, the new intent has the same numbers, and every rule-like sentence of the old
intent is in the new one. So two intents with the same task and roles do not share a workflow
when one has more business rules or another limit ("10000 USD" against "USD 20,000"). A workflow
stored without its intent is a hit only when every number of the new intent occurs in its JSON.
When it does not fit, the output says why; with `--workflow` the file is compiled and stored
beside it (under the key plus a short hash of the intent), else the host is told to write one. Without `--intent` nothing changes. The intent file should hold the intent and business rules only:
instructions to the host and case facts add false matches.

A rule that some path can skip is rejected with an example path; the host fixes the workflow.
An order rule (`before` / `after`) is also checked in the order the run really follows: each role
follows only its own part, so "E before Y" holds only if the role that sends Y has heard of E (it
sent or received E, or later received a message from a role that had). A rule that holds in the
written order but not in that order is rejected with an example path, as a race.
The compiler does not add steps by itself: a copied message cannot tell an approval from a
rejection, so it could put a made-up outcome before the real decision. (`repairRules` stays as a
compile option, off.)

## Typed facts (fields, sources, conditions, conflict check)

A judgement may say "fewer than N revisions", "iterations" or "rounds" without a duplicate
payload check when its two-message round trip is the enclosing loop's sole repeat path and
N is that loop's explicit bound. The gate already closes that path at the bound. Unbounded loops, different
counts and other value conditions still need their checks.

A workflow message may declare `"fields"`: each a type (`Money`, `Number`, `Int`, `Date`, `Bool`,
`Text`, or a list of words) and a source (`material`: in the sender's material; `received`: from
messages it received, sums and products allowed; `decided`: its own decision). The compiler writes
them into the protocol's payload (`total: Double, ..., note: String`), so nuScr validates them and
the gate checks the types. At run time the program also checks each value against its source (a
price that is not in the supplier's material is refused), the message's `"checks"` (expressions such
as `GoodsReceipt.received_date >= Delivery.delivery_date`), and each branch's `"if"` (a branch whose
condition is false is closed, and the ledger records it; `STJP_AUTO_BRANCH=on` lets the program pick
the only open business branch itself when its condition holds on known values, with no model call. It is
off by default: in the smoke runs, 3 of 66 such picks would have overridden a role's justified "not
decided" (a tie, a total above the budget approval) that the condition did not cover). A number in a condition or check must be a number of the
intent (`--intent`), else the workflow is rejected before nuScr projection. A message whose fields
come from material gets a "not yet" option, so a role with no facts stops along the protocol
and the final recipient is told. A field marked
`"may_be_missing": true` may instead be sent as `"not supplied"`: the message goes on, the receiver
decides what the gap means, and a condition that reads the field stays open. A stop whose reason
is the real-world date ("today is ...") is refused.

The conflict check (`"conflict_check": "<the fact in words>"` on a field) asks a cheap classifier one
narrow question before the message is sent: do the sender's facts give two or more different values
for that fact? A yes closes "can be sent", so only "not yet" stays open. It never judges a choice.
Set `STJP_REFEREE=decision` (Microsoft-Decision-1 on Azure AI Foundry: `STJP_DECISION_ENDPOINT`,
`STJP_DECISION_DEPLOYMENT`, an Azure CLI login, `STJP_AZURE_CONFIG_DIR` for its folder) or
`STJP_REFEREE=jev` (`STJP_JEV_KEY`); `STJP_REFEREE_THRESHOLD` (default 0.7). Off by default; a failed
call is recorded in the ledger and the message goes on unchecked. Briefs may be objects
`{"goal", "rules", "material"}`; only `material` counts as the role's facts.

`STJP_REFEREE=foundry` uses a prompt agent on `AZURE_AI_PROJECT_ENDPOINT`, with deployment
`STJP_REFEREE_MODEL` (or `AZURE_OPENAI_DEPLOYMENT`) and `az login`. It works independently of the
Claude Code host and needs no Anthropic key. It uses the current Agent Service API, retains a
conversation per check, and records the model, response/conversation IDs and usage in each
`conflict_check` ledger entry. Its answer is binary (`p` is 0 or 1, not a calibrated confidence).
The question follows one fact across names, fields and documents; distinct facts are not a
conflict, and an explicit reconciliation can settle it. The lexical static check cannot prove
that arbitrary paraphrases name the same fact; this runtime verification is optional and model-based.
Generic collection words (`entry`, `item`, `record`) do not by themselves make a cached field a
material misfit; business qualifiers and runtime value-source checks still apply.
Stored-design summaries expose conflict-check descriptions and honest-stop/recovery paths too.
They are bounded previews, not proofs that two designs are equivalent; inspect the full workflow
when a preview is truncated.

An object brief without `material` supplies no facts. A required message check must
evaluate to true. A false or unknown check rejects the message. For a batch, checks
see earlier messages in that batch before anything is delivered. Conditions that are
false stay closed even if every branch is closed. The message budget also limits
each admitted message, including messages sent by code.
Explicit `material` and `received` sources also apply to `Text`, `Bool`, and word-list
fields: the literal value must occur in the source text (case-insensitive, with whitespace normalized).
Text, boolean, and word-list fields without an explicit source still default to `decided`.

## Validate the interaction of existing code (any language)

A coding agent can check how the agents, services or executors of a program message each other, and change
the code file to the validated version. The program can be Python, C#, TypeScript or any other language, with
any other code around the interaction. No team is run. The skill's `reference/code.md` tells the agent the
five steps:

| Step | Who | What |
|---|---|---|
| 1. Read | the agent | writes `reading.json`: only the messages, decisions and loops, each message with the line that sends it |
| 2. Check and repair | `stjp code-check` | ties every message to its line and every sending line to a message; the ProtoGuard checker validates the workflow and, when needed, repairs it with branch notices |
| 3. Rewrite | the agent, then `stjp code-rewrite` | the agent writes line edits that add the notices; code applies them to a copy and refuses a copy that changed an original send or added a send that is no notice |
| 4. Check again | a fresh subagent, then `stjp code-confirm` | the subagent reads the copy knowing only the names; code compares its reading with the accepted workflow |
| 5. Show and apply | `stjp code-confirm --write` | the agent shows the change and asks the user; the file is written only after a verified check and only if it did not change meanwhile |

    stjp code-check   --file orders.py --reading reading.json
    stjp code-rewrite --file orders.py --edits edits.json
    stjp code-confirm --file orders.py --reading .stjp/code/<name>/readback.json
    stjp code-confirm --file orders.py --write

Checked by code: which messages exist, where they are sent, that the rewrite keeps every original sending
line and adds only the notices, and that the second reading is the accepted workflow. Resting on the
agent's two readings: the order of the messages and which branch they are in. Not checked: how each role
receives a notice, and whether the code builds and runs; the agent is told to build it and run every
branch. The line check expects each message to be sent by a call on one line. No model or key besides the
coding agent's own is used. The work files are in `.stjp/code/<name>/` and are removed after `--write`.
`lib/code-validate.js` holds the checks and `lib/code-commands.js` the three commands; ProtoGuard Lab runs


## A result is final

After a code-run session of a workflow ends with a result, `stjp run` refuses a new run of the
same workflow in the same project (`.stjp/`): "This session has a result, and it is final", with
the path of that session's ledger. A result is `complete`, or an open decision that a role
reported honestly: `unresolved`, `blocked` or `undecided`. To run the team again on purpose, add
`--again "<what changed>"`; the reason is written into the new session and its ledger. A session
that failed (`role_failed`, `step_limit`, `livelock`, `stalled`) has no result and does not block
a new run. This is code, not skill text.

## Optional: the confidence gate

The confidence gate is **off by default**. Turn it on for one run with `--confidence on`,
or for every run with `stjp config confidence on` (or `STJP_CONFIDENCE=on`). When it is on:

1. A role at a **decision** (two or more message labels it may send now) adds
   `"confidence": <0 to 1>` to its answer. Only this score comes from the LLM.
2. The code compares the score with the **threshold** (default `0.7`). A score below the
   threshold is not delivered. The role decides again.
3. After the **retries** (default `2`, so up to 3 decisions), a score that is still low
   stops the run. The code sends the choice's `Undecided` message to every role in the
   choice. The outcome is `UNDECIDED`, with the role, the options and every score, for example:
   `cannot decide at RevenueAnalyst: HighRevenue | StandardRevenue; confidence 0.4, 0.5, 0.5 after 3 tries (threshold 0.7)`.

Tune the gate with `--confidence-threshold <0-1>` and `--confidence-retries <0-10>`, the
settings `confidence_threshold` and `confidence_retries`, or `STJP_CONFIDENCE_THRESHOLD` and
`STJP_CONFIDENCE_RETRIES`. A flag overrides the environment, and the environment overrides
the settings.

**The Undecided branch.** At run time the code adds one more branch to each `choice` of the
stored protocol. In that branch, the chooser and each role that relays the choice send
`Undecided(reason: String)` along the path each role normally learns the choice from. nuScr
validates the result again before the run, so the stop is part of the validated protocol.
The stored workflow does not change. If nuScr rejects the result, the run uses the stored
protocol, and an undecided stop ends the session without a message; the run output says so.
The gate applies to `stjp run` only, not to the manual mode.
