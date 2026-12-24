"""The tool plan's achievability, decided by skillc on the workflow the plugin compiled."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from protoguard_maf import achievability as ach
from protoguard_maf import load_workflow

FIXTURES = Path(__file__).parent / 'fixtures'
SALES = FIXTURES / 'sales-digest--ef1bef10'
EVALUATION = FIXTURES / 'evaluation-run--0236c85e'
EXPENSE = FIXTURES / 'expense-approval--48155f19'


def test_the_workflow_becomes_a_pack_with_one_capability_per_tool_use():
    pack, bindings, info = ach.workflow_to_pack(ach.workflow_of(load_workflow(SALES)))
    assert pack['roles'] == ['Analyst', 'Writer'] and list(pack['capabilities']) == ['SalesDB.Query']
    assert pack['capabilities']['SalesDB.Query']['owner'] == 'Analyst' and pack['capabilities']['SalesDB.Query']['add'] == ['SalesDB:Rows']
    assert bindings == {'SalesDB.Query': {'via': 'mock', 'needs': []}}
    assert info['goal_predicates'] == ['SalesDB:Rows'] and info['goal_kind'] == 'spine'
    assert pack['protocol'] == [{'act': {'cap': 'SalesDB.Query', 'by': 'Analyst'}}, {'msg': {'from': 'Analyst', 'to': 'Writer', 'label': 'Report'}}]


def test_a_tool_the_runtime_has_is_achievable_and_one_it_lacks_is_impossible():
    pytest.importorskip('skillc')
    wf = ach.workflow_of(load_workflow(SALES))
    report = ach.check_workflow(wf, 'in-process')
    assert report['available'] and report['verdict'] == 'ACHIEVABLE', report
    assert 'SalesDB' in report['ce']
    line = ach.summary_line(report)
    assert 'ACHIEVABLE' in line and 'goal SalesDB:Rows' in line
    wf['roles'] = {'SalesDB': {'kind': 'tool', 'via': 'sales_api', 'needs': ['sales_account']}}
    report = ach.check_workflow(wf, 'in-process')
    assert report['verdict'] == 'IMPOSSIBLE' and 'SalesDB.Query' in report['withdrawn'], report
    assert 'withdrawn SalesDB.Query' in ach.summary_line(report)


def test_a_process_role_is_a_participant_that_chooses_its_outcome():
    pack, bindings, info = ach.workflow_to_pack(ach.workflow_of(load_workflow(EVALUATION)))
    assert 'Pipeline' in pack['roles']
    assert bindings == {'Pipeline.RunExperiment': {'via': 'local_process', 'needs': []}}
    choice = next(step['choice'] for step in pack['protocol'] if 'choice' in step)
    assert choice['by'] == 'Pipeline' and set(choice['branches']) == {'TheJobCompleted', 'TheJobFailed'}
    assert choice['branches']['TheJobCompleted'][0] == {'msg': {'from': 'Pipeline', 'to': 'Experiment', 'label': 'Completed'}}


def test_a_workflow_without_tool_roles_has_nothing_to_bind():
    pytest.importorskip('skillc')
    report = ach.check_workflow(ach.workflow_of(load_workflow(EXPENSE)))
    assert report['status'] == 'no_tool_roles'
    assert ach.summary_line(report).startswith('achievability (skillc): the workflow declares no tool')


def test_the_command_prints_the_verdict(capsys):
    pytest.importorskip('skillc')
    from protoguard_maf import runner
    assert runner.main(['achievability', '--workflow', str(SALES)]) == 0
    out = capsys.readouterr().out
    assert 'ACHIEVABLE' in out
    assert runner.main(['achievability', '--workflow', str(SALES), '--runtime', 'foundry-hosted', '--json']) == 1   # no "mock" tool there
    report = json.loads(capsys.readouterr().out)
    assert report['verdict'] == 'IMPOSSIBLE' and report['runtime'] == 'foundry-hosted'
