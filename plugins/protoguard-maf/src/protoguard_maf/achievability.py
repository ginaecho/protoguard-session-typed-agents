"""Achievability of a workflow's tool plan, decided by skillc (ProtoGuard v0.2, a port of the
Studio's achievability module).

ProtoGuard answers whether the interaction is safe (who sends what to whom, in what order, no
deadlock) and gates each message. skillc (the Skill Achievability Compiler, a z3 checker, sound
for refutation, with no model in the decision) answers whether the plan is achievable with the
tools and permissions the runtime actually has. This module turns a workflow with tool roles
into a skillc pack, binds every tool role to a runtime manifest (its `via` and `needs`) and runs
skillc's check.

Mapping (one direction, workflow -> pack): an agent-to-agent message is a `msg` step; an agent's
request to a tool role and the tool's reply are one `act` step by the agent, of the capability
`<Tool>.<RequestLabel>`, which adds the predicate `<Tool>:<ReplyLabel>`; a decision is a
`choice`; a loop and a repeat are `rec` and `continue`. The goal is every tool result the
workflow obtains on its unconditional spine (or, failing that, the results every branch of the
first decision obtains).

IMPOSSIBLE is a proof, relative to the manifest, that the tool plan cannot reach its goal (a tool
the runtime does not have, a resource it does not grant, a result a later step needs that no step
produces). ACHIEVABLE means structurally admissible, not guaranteed. skillc is optional: without
it the report says so and nothing is decided.

    python -m protoguard_maf achievability --workflow <id> [--runtime in-process|foundry-hosted]
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .program_roles import RoleSpec, parse_role_kinds, program_played
from .store import StoredWorkflow

# What this package can play itself, as a skillc runtime manifest.
IN_PROCESS_RUNTIME = {
    'name': 'protoguard-in-process',
    'description': 'ProtoGuard playing tool and process roles in its own process: a deterministic mock from the '
                   'case material, an echo, an isolated Python interpreter (opt-in), a scripted process, and a real '
                   'OS process from the operator\'s allow-list. No network, no accounts.',
    'tools': {
        'mock': 'answer a request with the tool\'s case material, or a marked simulated result',
        'echo': 'return the request as the result',
        'python': 'run the request as a Python script in an isolated interpreter (opt-in)',
        'function': 'the user\'s own function, bound in code',
        'mock_process': 'a process role: a scripted job that accepts at once and reports the outcome the case material says',
        'local_process': 'a process role: a real OS process from the operator\'s command allow-list, outcome from its exit code',
    },
    'grants': ['local_process'],
    'lacks': ['network access', 'accounts and credentials', 'the Foundry toolbox'],
    'forbid_effects': [],
    'software': 'none',
}
RUNTIMES = ('in-process', 'foundry-hosted')


def runtime_manifest(name: str = 'in-process') -> dict:
    """A runtime manifest by name: this package's own, or one shipped with skillc."""
    if name in ('in-process', IN_PROCESS_RUNTIME['name']):
        return dict(IN_PROCESS_RUNTIME)
    from skillc.frontend.runtime import load_runtime
    rt = load_runtime(name)
    return {'name': rt.name, 'description': rt.description, 'tools': dict(rt.tools), 'grants': list(rt.grants),
            'lacks': list(rt.lacks), 'forbid_effects': list(rt.forbid_effects), 'software': rt.software}


def _tag(text: str, index: int) -> str:
    words = [w for w in ''.join(c if c.isalnum() else ' ' for c in str(text or '')).split() if w]
    tag = ''.join(w[:1].upper() + w[1:] for w in words[:5])
    return tag if tag and tag[0].isalpha() else f'Branch{index + 1}'


def workflow_to_pack(workflow: dict, specs: dict[str, RoleSpec] | None = None) -> tuple[dict, dict, dict]:
    """(pack, bindings, info) for a workflow with tool or process roles."""
    specs = parse_role_kinds(workflow.get('roles')) if specs is None else specs
    tools = program_played(specs)
    capabilities: dict[str, dict] = {}
    bindings: dict[str, dict] = {}
    uses: list[dict] = []
    participants: list[str] = []

    def role(name: str) -> None:
        if name not in tools and name not in participants:
            participants.append(name)

    def participant(name: str) -> None:
        if name not in participants:
            participants.append(name)

    def convert(steps: Any, path: tuple = ()) -> list[dict]:
        out: list[dict] = []
        pending: dict[str, tuple[str, str]] = {}
        for step in steps if isinstance(steps, list) else []:
            if not isinstance(step, dict) or len(step) != 1:
                continue
            kind, value = next(iter(step.items()))
            if kind == 'message' and isinstance(value, dict):
                sender, to, label = str(value.get('from', '')), str(value.get('to', '')), str(value.get('label', ''))
                if to in tools:
                    role(sender)
                    pending[to] = (sender, label)
                    continue
                if sender in tools and sender not in pending:
                    participant(sender)                   # a process reporting its outcome inside its choice
                    out.append({'msg': {'from': sender, 'to': to, 'label': label}})
                    continue
                if sender in tools:
                    agent, request = pending.pop(sender, (to, ''))
                    cap = f'{sender}.{request or label}'
                    pred = f'{sender}:{label}'
                    spec = tools[sender]
                    capabilities.setdefault(cap, {'owner': agent, 'pre': True, 'add': [pred], 'del': [], 'assigns': {}, 'nondet': {}})
                    bindings.setdefault(cap, {'via': spec.via, 'needs': list(spec.needs)})
                    uses.append({'tool': sender, 'agent': agent, 'request': request, 'reply': label, 'capability': cap,
                                 'predicate': pred, 'path': list(path)})
                    out.append({'act': {'cap': cap, 'by': agent}})
                    continue
                role(sender)
                role(to)
                out.append({'msg': {'from': sender, 'to': to, 'label': label}})
                if isinstance(value.get('not_yet'), list):
                    out.extend(convert(value['not_yet'], path + ('not_yet',)))
            elif kind == 'decision' and isinstance(value, dict):
                by = str(value.get('by', ''))
                participant(by) if by in tools else role(by)
                branches: dict[str, list] = {}
                for i, b in enumerate(value.get('branches') or []):
                    if not isinstance(b, dict):
                        continue
                    tag = _tag(b.get('when'), i)
                    while tag in branches:
                        tag += 'X'
                    branches[tag] = convert(b.get('steps'), path + (f'{by}:{tag}',))
                out.append({'choice': {'by': by, 'branches': branches}})
            elif kind == 'loop' and isinstance(value, dict):
                name = str(value.get('name', 'L')) or 'L'
                out.append({'rec': {'name': name, 'body': convert(value.get('steps'), path + (f'loop:{name}',))}})
            elif kind == 'repeat':
                out.append({'continue': str(value)})
        return out

    protocol = convert(workflow.get('steps'))
    spine = [u['predicate'] for u in uses if not u['path']]
    goal_kind = 'spine'
    if not spine and uses:
        first: dict[str, set] = {}
        for u in uses:
            if u['path'] and u['path'][0].split(':')[0] not in ('loop', 'not_yet'):
                first.setdefault(u['path'][0], set()).add(u['predicate'])
        common = set.intersection(*first.values()) if first else set()
        spine = sorted(common)
        goal_kind = 'common_branches' if spine else 'none'
    goal: Any = spine[0] if len(spine) == 1 else {'and': spine} if spine else True
    pack = {'name': str(workflow.get('workflow_name') or 'workflow'), 'roles': participants, 'capabilities': capabilities,
            'protocol': protocol, 'goal': goal, 'init_true': [], 'init_constraints': []}
    info = {'tool_roles': sorted(tools), 'uses': uses, 'goal_predicates': spine, 'goal_kind': goal_kind}
    return pack, bindings, info


def workflow_of(stored: StoredWorkflow) -> dict:
    """The workflow JSON the plugin compiled (stored next to the analysis), with the role kinds
    the compiler recorded."""
    file = stored.path / 'workflow.json'
    if not file.is_file():
        raise FileNotFoundError(f'{stored.id}: no workflow.json next to the analysis; the achievability check reads the '
                                'workflow the plugin compiled')
    wf = json.loads(file.read_text(encoding='utf-8-sig'))
    if 'roles' not in wf and stored.role_kinds:
        wf['roles'] = stored.role_kinds
    return wf


def check_workflow(workflow: dict, runtime: str = 'in-process') -> dict:
    """Bind the workflow's tool roles to the runtime and decide achievability with skillc. Never
    raises for a missing skillc: the report then says available: False."""
    try:
        import skillc
        from skillc import check
        from skillc.frontend.ce import render_ce
        from skillc.frontend.runtime import Runtime, bind_runtime
    except ImportError as exc:
        return {'available': False, 'status': 'skillc_missing', 'detail': f'skillc is not installed: {type(exc).__name__}: {exc}'}
    specs = parse_role_kinds(workflow.get('roles'))
    tools = program_played(specs)
    if not tools:
        return {'available': True, 'status': 'no_tool_roles', 'runtime': runtime, 'skillc': skillc.__version__,
                'detail': 'the workflow declares no tool or process role; nothing to bind'}
    pack, bindings, info = workflow_to_pack(workflow, specs)
    manifest = Runtime.from_dict(runtime_manifest(runtime))
    report: dict[str, Any] = {'available': True, 'runtime': manifest.name, 'skillc': skillc.__version__,
                              'tool_roles': info['tool_roles'], 'uses': info['uses'], 'goal_predicates': info['goal_predicates'],
                              'goal_kind': info['goal_kind'], 'ce': render_ce(pack, bindings)}
    if not info['uses']:
        report.update(status='no_tool_use', detail='tool roles are declared but never asked anything')
        return report
    bound = bind_runtime(pack, bindings, manifest)
    report.update(withdrawn=dict(bound.withdrawn), blocked={k: list(v) for k, v in bound.blocked.items()}, pruned=list(bound.pruned))
    if info['goal_kind'] == 'none':
        report.update(status='withdrawn' if bound.withdrawn or bound.blocked else 'bound', verdict=None, reason=None,
                      detail='tool uses sit only on some branches, so no reachability goal was set; '
                             + ('a tool the runtime lacks was withdrawn' if bound.withdrawn or bound.blocked
                                else 'every tool role is bound to a runtime tool'))
        return report
    verdict = check(bound.pack)
    report.update(status=verdict.label.lower(), verdict=verdict.label, reason=verdict.reason, detail=verdict.detail,
                  witness=list(verdict.witness), frontier=list(verdict.frontier), pack_digest=verdict.pack_digest,
                  obligations=list(verdict.obligations))
    return report


def summary_line(report: dict) -> str:
    """One line for a log."""
    if not report.get('available'):
        return 'achievability (skillc): not checked, ' + str(report.get('detail', ''))
    status = report.get('status')
    if status in ('no_tool_roles', 'no_tool_use'):
        return f"achievability (skillc): {report.get('detail')}"
    parts = [f"achievability (skillc {report.get('skillc')}, runtime {report.get('runtime')}): {report.get('verdict') or status}"]
    if report.get('reason') and report.get('reason') != 'OK':
        parts.append(f"{report['reason']}: {str(report.get('detail'))[:200]}")
    if report.get('withdrawn'):
        parts.append('withdrawn ' + ', '.join(f'{k} (via {v})' for k, v in report['withdrawn'].items()))
    if report.get('blocked'):
        parts.append('blocked ' + ', '.join(f"{k} (needs {', '.join(v)})" for k, v in report['blocked'].items()))
    if report.get('goal_predicates'):
        parts.append('goal ' + ' and '.join(report['goal_predicates']))
    return '; '.join(parts)
