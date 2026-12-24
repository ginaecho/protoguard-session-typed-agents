# Plugins

Two ways to use ProtoGuard inside tools you already work with. Both use the same idea as the core:
a validated protocol, a gate and a scheduler in code.

## Contents

- [Which one do I need?](#which-one-do-i-need)
- [The plugin for Claude Code and GitHub Copilot](#the-plugin-for-claude-code-and-github-copilot)
- [ProtoGuard for Microsoft Agent Framework](#protoguard-for-microsoft-agent-framework)
- [How the plugins relate to the paper](#how-the-plugins-relate-to-the-paper)

## Which one do I need?

| You use | Take | Language |
|---|---|---|
| Claude Code or GitHub Copilot CLI, and want a team of subagents to follow a checked process | [`plugins/stjp-workflows`](../plugins/stjp-workflows/README.md) | Node.js |
| Microsoft Agent Framework agents of your own | [`plugins/protoguard-maf`](../plugins/protoguard-maf/README.md), together with the plugin above | Python |
| Neither: you want to run the paper's benchmarks or your own team from Python | the core, [`protoguard/`](../protoguard/) | Python |

## The plugin for Claude Code and GitHub Copilot

[`plugins/stjp-workflows`](../plugins/stjp-workflows/README.md)

You describe a process in your own words. The assistant writes it down as a workflow: roles,
messages, decisions and rules. Code then does three things:

1. **Check.** It compiles the workflow to a global protocol and validates it with nuScr. A faulty
   workflow comes back with the reason.
2. **Run.** A scheduler asks only the roles that may act. A gate delivers only the messages that the
   protocol allows. A refused role reads why and tries again.
3. **Record.** A ledger keeps every delivered and refused message.

Beyond the core, the plugin has:

| Feature | Meaning |
|---|---|
| **Intent check** | A second look at whether the compiled workflow says what your description asked for |
| **Typed facts** | A message can carry named values with a type (money, date, number) and a stated source, and the program checks them |
| **Tools as roles** | A role can be a tool or a program in place of an agent. The protocol decides when it may be asked |

Start here: [the plugin's README](../plugins/stjp-workflows/README.md), then
[its reference](../plugins/stjp-workflows/REFERENCE.md).

## ProtoGuard for Microsoft Agent Framework

[`plugins/protoguard-maf`](../plugins/protoguard-maf/README.md)

A Python package that runs a workflow stored by the plugin above with your own Microsoft Agent
Framework agents. Each role is an ordinary agent of that framework. The package decides who acts,
admits only the messages each role's contract allows, and delivers each message only to its receiver.
The result is an ordinary workflow object of the framework, so it can be hosted like any other.

## How the plugins relate to the paper

The paper's experiments were run with the runtime in [`protoguard/`](../protoguard/), not with the
plugins. The plugins apply the same mechanism (validated protocol, projected contracts, gate,
scheduler) to interactive use, and they add features that the paper does not evaluate.
