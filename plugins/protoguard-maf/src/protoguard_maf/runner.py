"""The runner: one short Python file that runs a stored ProtoGuard workflow with the user's own
MAF agents as its roles, or with plain agents on a chat client when the user has no agents yet.

The ProtoGuard plugin's skill drafts the intent with the user, compiles and stores the workflow
(`stjp plan`); this module writes the file that runs it, so the wrapper is produced by code and
checked against the stored workflow instead of being typed by hand:

    python -m protoguard_maf emit --workflow <id> [--agents my_agents:make_agents]
        [--briefs briefs.json] [--out run_protoguard.py] [--client foundry|azure-openai]
    python -m protoguard_maf check --workflow <id> --agents my_agents:make_agents

`--agents module:function` names a function in the user's code that builds the agents (the same
`Agent(...)` calls the user's code already has) and returns them as a dict by role name, or as a
list whose agents carry the role as their `name`. `check` imports it, calls it, and reports which
roles of the stored workflow it covers and which it does not. Without `--agents`, every role is a
plain agent on the chat client the runner builds from environment variables.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from .program_roles import is_program_role, parse_role_kinds
from .store import StoredWorkflow, load_workflow

CLIENTS = {
    'foundry': {
        'imports': ['from agent_framework.foundry import FoundryChatClient',
                    'from azure.identity import DefaultAzureCredential'],
        'env': ['FOUNDRY_PROJECT_ENDPOINT', 'AZURE_AI_MODEL_DEPLOYMENT_NAME'],
        'build': ['return FoundryChatClient(project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],',
                  '                         model=os.environ["AZURE_AI_MODEL_DEPLOYMENT_NAME"],',
                  '                         credential=DefaultAzureCredential(process_timeout=60))'],
    },
    'azure-openai': {
        # the OpenAI client awaits its api_key callable, so the token provider must be the async one
        'imports': ['from agent_framework.openai import OpenAIChatCompletionClient',
                    'from azure.identity.aio import DefaultAzureCredential, get_bearer_token_provider'],
        'env': ['AZURE_OPENAI_ENDPOINT', 'AZURE_AI_MODEL_DEPLOYMENT_NAME'],
        'build': ['credential = DefaultAzureCredential(process_timeout=60)   # the Azure CLI can take longer than the 10 s default to answer',
                  'CLOSERS.append(credential.close)          # the async credential keeps an HTTP session open until closed',
                  'token = get_bearer_token_provider(credential, "https://cognitiveservices.azure.com/.default")',
                  'return OpenAIChatCompletionClient(os.environ["AZURE_AI_MODEL_DEPLOYMENT_NAME"], api_key=token,',
                  '                                  base_url=os.environ["AZURE_OPENAI_ENDPOINT"].rstrip("/") + "/openai/v1")'],
    },
}


def parse_factory(spec: str) -> tuple[str, str]:
    """'module:function' -> (module, function); 'module' alone means module:make_agents."""
    module, _, function = spec.partition(':')
    if not module or module.endswith('.py') or '/' in module or '\\' in module:
        raise ValueError(f'--agents needs a Python module and function, as "my_agents:make_agents" (got {spec!r})')
    return module, function or 'make_agents'


def agents_by_role(made: Any) -> dict[str, Any]:
    """The factory's result as a dict by role: a mapping as it is, a list keyed by each agent's name."""
    if isinstance(made, Mapping):
        return dict(made)
    if isinstance(made, Sequence) and not isinstance(made, (str, bytes)):
        out: dict[str, Any] = {}
        for agent in made:
            name = getattr(agent, 'name', None)
            if not name:
                raise ValueError('an agent in the list has no name; return a dict {role: agent} instead')
            if name in out:
                raise ValueError(f'two agents are named {name}; return a dict {{role: agent}} instead')
            out[name] = agent
        return out
    raise ValueError(f'the agent factory must return a dict {{role: agent}} or a list of named agents, not {type(made).__name__}')


def load_factory(spec: str, folder: str | os.PathLike | None = None):
    """Import the user's factory function. The folder (where the user's code is) goes first on sys.path."""
    module, function = parse_factory(spec)
    if folder is not None and str(Path(folder).resolve()) not in [str(Path(p).resolve()) for p in sys.path if p]:
        sys.path.insert(0, str(Path(folder).resolve()))
    mod = importlib.import_module(module)
    try:
        return getattr(mod, function)
    except AttributeError:
        raise ValueError(f'{module} has no function {function}; give --agents {module}:<function>') from None


def check_agents(stored: StoredWorkflow, spec: str, folder: str | os.PathLike | None = None) -> dict:
    """Call the factory and compare its roles with the stored workflow's. Returns
    {covered, missing, unknown}: missing roles run on the chat client, unknown ones are an error."""
    agents = agents_by_role(load_factory(spec, folder)())
    for role, agent in agents.items():
        if not callable(getattr(agent, 'run', None)) and not is_program_role(agent):
            raise ValueError(f'the agent for {role} ({type(agent).__name__}) is not a MAF agent: it has no run()')
    played = {r for r, s in parse_role_kinds(stored.role_kinds).items() if s.program_played}
    return {'covered': [r for r in stored.roles if r in agents],
            'by_code': [r for r in stored.roles if r in agents and is_program_role(agents[r])],
            'declared': [r for r in stored.roles if r in played and r not in agents],
            'missing': [r for r in stored.roles if r not in agents and r not in played],
            'unknown': [r for r in agents if r not in stored.roles]}


def _q(s: str) -> str:
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def emit_runner(stored: StoredWorkflow, *, agents: str | None = None, briefs: str = 'briefs.json',
                client: str = 'foundry', host_name: str | None = None) -> str:
    """The text of the runner file."""
    if client not in CLIENTS:
        raise ValueError(f'--client must be one of {", ".join(CLIENTS)} (got {client!r})')
    c = CLIENTS[client]
    factory = parse_factory(agents) if agents else None
    roles = ', '.join(stored.roles)
    head = [
        '"""ProtoGuard runner for the stored workflow ' + stored.id + ' (' + stored.task + ').',
        'Roles: ' + roles + '.',
        '',
        'Local run:   python ' + 'run_protoguard.py [first input]      (prints the ledger, then the result)',
        'Foundry:     python ' + 'run_protoguard.py --host              (the whole team as one hosted agent)',
        '',
        'Written by: python -m protoguard_maf emit --workflow ' + stored.id
        + (' --agents ' + agents if agents else '') + '. Edit it freely.',
        '"""',
        'from __future__ import annotations',
        '',
        'import asyncio',
        'import json',
        'import os',
        'import sys',
        'from pathlib import Path',
        '',
        'from protoguard_maf import ProtoGuardBuilder, load_workflow',
        '',
        'if hasattr(sys.stdout, "reconfigure"):          # agents write any character; a Windows console may not',
        '    sys.stdout.reconfigure(encoding="utf-8", errors="replace")',
        '',
        'HERE = Path(__file__).resolve().parent',
        'WORKFLOW = ' + _q(stored.id) + '      # stored by `stjp plan` in <folder>/.stjp/workflows or ~/.stjp/workflows',
        'BRIEFS = HERE / ' + _q(briefs) + '      # {role: brief, "_shared": "..."}; a role without a brief gets only its contract',
        'ROLES = [' + ', '.join(_q(r) for r in stored.roles) + ']',
        '',
        '',
    ]
    if factory:
        agents_fn = [
            'def make_agents() -> dict:',
            '    """Your own MAF agents, one per role (' + roles + ').',
            '    Each keeps its own instructions and tools; ProtoGuard adds the role\'s contract on top."""',
            '    sys.path.insert(0, str(HERE))',
            '    from ' + factory[0] + ' import ' + factory[1],
            '    from protoguard_maf.runner import agents_by_role',
            '    return agents_by_role(' + factory[1] + '())',
            '',
            '',
        ]
    else:
        agents_fn = [
            'def make_agents() -> dict:',
            '    """No agents of your own yet: every role is a plain agent on make_client().',
            '    To use your own agent for a role, return it here: {"' + stored.roles[0] + '": my_agent, ...}."""',
            '    return {}',
            '',
            '',
        ]
    client_fn = [
        'def make_client():',
        '    """The chat client for roles that have no agent of their own (' + client + '; env: ' + ', '.join(c['env']) + ').',
        '    Change this if your agents use another client."""',
        *('    ' + line for line in c['imports']),
        *('    ' + line for line in c['build']),
        '',
        '',
    ]
    body = [
        'def build() -> ProtoGuardBuilder:',
        '    stored = load_workflow(WORKFLOW, project=HERE)',
        '    agents = make_agents()',
        '    unknown = [r for r in agents if r not in stored.roles]',
        '    if unknown:',
        '        raise SystemExit(f"agents for roles the workflow does not have: {unknown}; roles: {stored.roles}")',
        '    briefs = json.loads(BRIEFS.read_text(encoding="utf-8-sig")) if BRIEFS.is_file() else {}',
        '    builder = ProtoGuardBuilder(stored).participants(agents)',
        '    builder.briefs({k: v for k, v in briefs.items() if k != "_shared"}, shared=str(briefs.get("_shared", "")))',
        '    if any(r not in agents for r in stored.roles):',
        '        builder.chat_client(make_client())',
        '    return builder',
        '',
        '',
        'CLOSERS: list = []      # async functions make_client() registers, awaited when a run ends',
        '',
        '',
        'async def run_once(text: str = "start") -> dict:',
        '    """One run. Prints each admitted message as it is admitted, then the result; returns the result."""',
        '    team = build().build()',
        '    result: dict = {}',
        '    try:',
        '        async for event in team.run(text, stream=True):',
        '            data = getattr(event, "data", None)',
        '            if getattr(event, "type", "") != "output" or not isinstance(data, str):',
        '                continue',
        '            if data.startswith("{"):',
        '                result = json.loads(data).get("protoguard_result", {})',
        '                print(json.dumps(result, indent=2, ensure_ascii=False))',
        '            else:',
        '                print(data, flush=True)',
        '    finally:',
        '        for close in CLOSERS:',
        '            await close()',
        '        CLOSERS.clear()',
        '    return result',
        '',
        '',
        'def host() -> None:',
        '    """The whole team as one MAF agent, served the way a Foundry hosted agent is."""',
        '    from agent_framework_foundry_hosting import ResponsesHostServer',
        '    ResponsesHostServer(build().build_agent(name=' + _q(host_name or f'protoguard-{stored.id}') + ')).run()',
        '',
        '',
        'if __name__ == "__main__":',
        '    if "--host" in sys.argv[1:]:',
        '        host()',
        '    else:',
        '        asyncio.run(run_once(" ".join(sys.argv[1:]) or "start"))',
        '',
    ]
    return '\n'.join(head + agents_fn + client_fn + body)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog='python -m protoguard_maf', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='command', required=True)
    for name in ('emit', 'check', 'achievability'):
        p = sub.add_parser(name)
        p.add_argument('--workflow', required=True, help='the stored workflow: its id, or its folder')
        p.add_argument('--agents', help='module:function that builds your agents (dict by role, or named list)')
        p.add_argument('--project', default='.', help='the folder where stjp plan ran and where your code is (default: here)')
    a = sub.choices['achievability']
    a.add_argument('--runtime', default='in-process', help='the runtime manifest to bind the tool roles to: in-process (what this '
                   'package plays itself) or foundry-hosted (skillc\'s description of a hosted agent\'s toolbox)')
    a.add_argument('--json', action='store_true', help='print the full report as JSON')
    e = sub.choices['emit']
    e.add_argument('--briefs', default='briefs.json', help='the briefs file next to the runner (default briefs.json)')
    e.add_argument('--client', default='foundry', choices=sorted(CLIENTS), help='chat client for roles without an agent')
    e.add_argument('--out', default='run_protoguard.py', help='where to write the runner (- for stdout)')
    e.add_argument('--host-name', help='name of the hosted agent (default protoguard-<workflow id>)')
    e.add_argument('--no-check', action='store_true', help='do not import the agent factory before writing')
    args = ap.parse_args(argv)

    stored = load_workflow(args.workflow, project=args.project)
    if args.command == 'achievability':
        from . import achievability
        report = achievability.check_workflow(achievability.workflow_of(stored), args.runtime)
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
        else:
            print(achievability.summary_line(report))
            if report.get('ce'):
                print(report['ce'])
        return 0 if report.get('available') and report.get('status') not in ('impossible',) else 1
    if args.command == 'check' or (args.agents and not args.no_check):
        if not args.agents:
            ap.error('check needs --agents module:function')
        found = check_agents(stored, args.agents, args.project)
        print(f'workflow {stored.id}: roles {", ".join(stored.roles)}')
        if found['covered']:
            print(f'  your agents cover: {", ".join(found["covered"])}'
                  + (f' (played by your code: {", ".join(found["by_code"])})' if found['by_code'] else ''))
        if found['declared']:
            print(f'  played by the program from the stored declaration: {", ".join(found["declared"])}')
        if found['missing']:
            print(f'  no agent for: {", ".join(found["missing"])} (they run as plain agents on the chat client)')
        if found['unknown']:
            print(f'  ERROR: agents for roles the workflow does not have: {", ".join(found["unknown"])}; '
                  'rename them to the workflow\'s roles, or the roles to theirs')
            return 1
        if args.command == 'check':
            return 0
    text = emit_runner(stored, agents=args.agents, briefs=args.briefs, client=args.client, host_name=args.host_name)
    if args.out == '-':
        sys.stdout.write(text)
    else:
        out = Path(args.project) / args.out if not Path(args.out).is_absolute() else Path(args.out)
        out.write_text(text, encoding='utf-8')
        print(f'wrote {out}: run it with `python {out.name}` (local) or `python {out.name} --host` (Foundry hosted agent)')
    return 0
