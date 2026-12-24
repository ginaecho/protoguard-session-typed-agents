# ProtoGuard plugin for Claude Code and GitHub Copilot

When a task needs several cooperating agents, this plugin lets your coding assistant run them
under a checked protocol. The assistant writes the workflow; code compiles it, validates it and
enforces it while the agents run.

1. **Draft.** You describe the process. The assistant writes down the roles, messages, decisions
   and rules, and you confirm them.
2. **Check.** Code compiles the workflow to a global protocol, validates it and projects it with
   nuScr. A faulty workflow comes back with the reason. A valid one is stored and reused.
3. **Run.** The scheduler asks only roles that may act. The gate delivers only messages that the
   protocol allows. A refused role reads why and tries again. The ledger records everything.

## Contents

- [Install](#install)
- [Use it](#use-it)
- [Try it from the command line](#try-it-from-the-command-line)
- [See it side by side](#see-it-side-by-side)
- [Use it with Microsoft Agent Framework](#use-it-with-microsoft-agent-framework)
- [More](#more)

## Install

You need Node.js 18 or later, and Claude Code or GitHub Copilot CLI, signed in.

```bash
git clone https://github.com/ginaecho/protoguard-session-typed-agents.git
```

```bash
cd protoguard-session-typed-agents
```

```bash
node plugins/stjp-workflows/bin/stjp.js setup
```

`setup` downloads nuScr once and checks its SHA-256. If `nuscr.dev` is blocked on your network,
download [the same file from nuScr's repository](https://raw.githubusercontent.com/nuscr/nuscr/gh-pages/live.bc.js)
and run `setup --from live.bc.js`.

Then start your assistant with the plugin:

```bash
claude --plugin-dir ./plugins/stjp-workflows
```

For GitHub Copilot CLI, write `copilot` in place of `claude`. The plugin is loaded for that session, so
use the same command each time.

## Use it

Ask in your own words, for example:

```text
Run this process as a team of subagents, one per role: Customer, SupportAgent, FinanceApprover.
A refund above 150 EUR needs finance approval before the customer is told the outcome.
```

## Try it from the command line

The folder [`example/`](example/) holds a refund process: the intent, the workflow and one brief
per role. This command compiles and checks it. It calls no model:

```bash
node plugins/stjp-workflows/bin/stjp.js plan --task refund --roles Customer,SupportAgent,FinanceApprover --workflow plugins/stjp-workflows/example/workflow.json --intent plugins/stjp-workflows/example/intent.txt
```

It prints `ACCEPTED` and an id such as `refund--7b8cf87f`. This command runs the team on your
signed-in Claude or Copilot account:

```bash
node plugins/stjp-workflows/bin/stjp.js run refund--7b8cf87f --briefs plugins/stjp-workflows/example/briefs.json --model <model id>
```

The run ends `COMPLETE`, or stops and names the role that could not go on and its reason. The log
is in `.stjp/runs/`.

## See it side by side

```bash
node plugins/stjp-workflows/demo/server.js
```

Open http://127.0.0.1:8790. The page runs one research task twice at the same time in Claude Code,
with and without the plugin, and compares the two. A run uses your Claude account.

## Use it with Microsoft Agent Framework

[`plugins/protoguard-maf`](../protoguard-maf/README.md) runs a stored workflow with your own
Microsoft Agent Framework agents.

## More

- [REFERENCE.md](REFERENCE.md): the intent check, typed facts, tools as roles, and settings.
- `node plugins/stjp-workflows/bin/stjp.js help`: every command.
- Tests: `npm test` in this folder.
