"""The emitted runner, end to end: `python -m protoguard_maf emit` writes run_protoguard.py next to
the user's agent code; the file imports the user's agents, wraps them with ProtoGuardBuilder on the
stored workflow, and runs the team. No model is called: the agents sit on scripted chat clients."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

from protoguard_maf import load_workflow, runner
from test_protoguard_maf import FIXTURE, Scripted, first_option

ROLES = ['Employee', 'Manager', 'Finance']


def project_with(tmp_path: Path, name: str, factory_code: str) -> Path:
    """A user's folder: her agent module, and the workflow stjp plan stored in .stjp/workflows."""
    folder = tmp_path / name
    shutil.copytree(FIXTURE, folder / '.stjp' / 'workflows' / FIXTURE.name)
    (folder / f'{name}_agents.py').write_text(textwrap.dedent(f'''
        import agent_framework as af
        from test_protoguard_maf import Scripted, first_option
        CLIENT = Scripted(first_option)
        {factory_code}
    '''), encoding='utf-8')
    return folder


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem + '_' + path.parent.name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def emit(folder: Path, *extra: str) -> Path:
    code = runner.main(['emit', '--workflow', FIXTURE.name, '--project', str(folder), *extra])
    assert code == 0
    return folder / 'run_protoguard.py'


def test_the_runner_wraps_the_users_agents_and_completes(tmp_path, capsys):
    folder = project_with(tmp_path, 'own', '''
        def make_agents():
            return {r: af.Agent(CLIENT, f"You are {r}.", name=r) for r in ("Employee", "Manager", "Finance")}
    ''')
    (folder / 'briefs.json').write_text(json.dumps({'Employee': 'claim 120 for a taxi', '_shared': 'Case 7'}), encoding='utf-8')
    path = emit(folder, '--agents', 'own_agents:make_agents')
    out = capsys.readouterr().out
    assert 'your agents cover: Employee, Manager, Finance' in out and 'wrote' in out

    mod = load_module(path)
    assert mod.ROLES == ROLES
    builder = mod.build()
    assert sorted(builder._agents) == sorted(ROLES) and builder._client is None    # all roles are hers; no client made
    assert builder._shared == 'Case 7' and builder._briefs['Employee'] == 'claim 120 for a taxi'

    result = asyncio.run(mod.run_once())
    assert result['outcome'] == 'complete'
    printed = capsys.readouterr().out
    assert '#1 Employee -> Manager : Claim(' in printed and '"outcome": "complete"' in printed


def test_a_named_list_of_agents_is_keyed_by_name_and_a_missing_role_gets_the_chat_client(tmp_path, capsys, monkeypatch):
    folder = project_with(tmp_path, 'two', '''
        def make_agents():
            return [af.Agent(CLIENT, "You are Employee.", name="Employee"), af.Agent(CLIENT, "You are Manager.", name="Manager")]
    ''')
    path = emit(folder, '--agents', 'two_agents')               # module alone means module:make_agents
    assert 'no agent for: Finance' in capsys.readouterr().out
    mod = load_module(path)
    made_client = []
    monkeypatch.setattr(mod, 'make_client', lambda: made_client.append(1) or Scripted(first_option))
    builder = mod.build()
    assert sorted(builder._agents) == ['Employee', 'Manager'] and made_client == [1]
    assert asyncio.run(mod.run_once())['outcome'] == 'complete'


def test_an_agent_for_a_role_the_workflow_does_not_have_is_refused(tmp_path, capsys):
    folder = project_with(tmp_path, 'bad', '''
        def make_agents():
            return {"Employee": af.Agent(CLIENT, "x", name="Employee"), "Auditor": af.Agent(CLIENT, "x", name="Auditor")}
    ''')
    code = runner.main(['check', '--workflow', FIXTURE.name, '--project', str(folder), '--agents', 'bad_agents:make_agents'])
    assert code == 1
    assert 'ERROR: agents for roles the workflow does not have: Auditor' in capsys.readouterr().out
    assert not (folder / 'run_protoguard.py').exists()
    with pytest.raises(ValueError, match='no function nope'):
        runner.check_agents(load_workflow(FIXTURE), 'bad_agents:nope', folder)


def test_without_agents_every_role_runs_on_the_chat_client(tmp_path, capsys, monkeypatch):
    folder = tmp_path / 'fresh'
    shutil.copytree(FIXTURE, folder / '.stjp' / 'workflows' / FIXTURE.name)
    path = emit(folder, '--client', 'azure-openai')
    text = path.read_text(encoding='utf-8')
    assert 'OpenAIChatCompletionClient' in text and 'return {}' in text
    # the OpenAI client awaits the api_key callable: a sync token provider fails at the first call
    assert 'from azure.identity.aio import DefaultAzureCredential, get_bearer_token_provider' in text
    assert 'sys.stdout.reconfigure(encoding="utf-8"' in text      # agents' output must print on a Windows console
    mod = load_module(path)
    monkeypatch.setattr(mod, 'make_client', lambda: Scripted(first_option))
    assert asyncio.run(mod.run_once('start'))['outcome'] == 'complete'


def test_the_factory_spec_is_checked():
    for bad in ('agents.py', 'a/b:make', ''):
        with pytest.raises(ValueError, match='--agents needs'):
            runner.parse_factory(bad)
    assert runner.parse_factory('team') == ('team', 'make_agents')
    with pytest.raises(ValueError, match='must return a dict'):
        runner.agents_by_role('Employee')
    with pytest.raises(ValueError, match='has no name'):
        runner.agents_by_role([object()])
    with pytest.raises(ValueError, match='--client must be one of'):
        runner.emit_runner(load_workflow(FIXTURE), client='other')
