"""ProtoGuard as a MAF orchestration, end to end with fake chat clients (no model is called).
The fixture is a real stored workflow: the ProtoGuard plugin compiled it and nuScr validated it."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import agent_framework as af
import pytest

from protoguard_maf import ProtoGuardBuilder, engine, load_workflow, new_session, run
from protoguard_maf.replies import actions_in, blocked_in

FIXTURE = Path(__file__).parent / 'fixtures' / 'expense-approval--48155f19'
# an option line of the turn text: {"to": "<Role>", "label": "<Label>", ...} (a pair's first object counts as the option)
OPTION = re.compile(r'^- (?:one answer, a JSON array: \[)?\{(?:"to": "(\w+)", )?"label": "(\w+)"', re.M)


class Scripted(af.BaseChatClient):
    """A chat client whose answers come from a function of the turn text it receives."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer
        self.calls: list[list[tuple[str, str]]] = []

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        async def respond():
            self.calls.append([(m.role, m.text) for m in messages])
            text = self.answer(messages[-1].text, len(self.calls))
            return af.ChatResponse(messages=[af.Message('assistant', [text])],
                                   usage_details={'input_token_count': 10, 'output_token_count': 5})
        return respond()


def options(turn: str) -> list[tuple[str, str]]:
    """The (label, receiver) pairs a turn offers."""
    return [(m.group(2), m.group(1)) for m in OPTION.finditer(turn)]


def first_option(turn: str, _n: int) -> str:
    label, to = options(turn)[0]
    # no "to": the runtime fills the receiver in from the protocol state
    return json.dumps({'label': label, 'payload': f'{label} details'} | ({'to': to} if to else {}))


def outputs(result) -> tuple[list[str], dict]:
    out = [o for o in result.get_outputs()]
    return out[:-1], json.loads(out[-1])['protoguard_result']


def test_the_stored_workflow_loads():
    stored = load_workflow(FIXTURE)
    assert stored.id == 'expense-approval--48155f19'
    assert sorted(stored.roles) == ['Employee', 'Finance', 'Manager']
    assert stored.analysis['efsms']['Manager']['transitions']


def test_a_maf_team_completes_and_each_message_reaches_only_its_receiver():
    client = Scripted(first_option)
    team = ProtoGuardBuilder(load_workflow(FIXTURE)).chat_client(client).briefs({'Employee': 'Claim 120 EUR for a train ticket.'}).build()
    lines, result = outputs(asyncio.run(team.run('start')))
    assert result['outcome'] == 'complete'
    assert any(': Claim(' in l for l in lines) and any(': Paid(' in l for l in lines)
    # Finance is told nothing about the Employee's claim: only messages sent to it reach it
    finance_turns = [c for c in client.calls if any('You are Finance' in t for r, t in c if r == 'system')]
    assert finance_turns and not any('Claim details' in t for c in finance_turns for _, t in c)


def test_the_gate_rejects_a_message_the_contract_does_not_allow_and_asks_again():
    def answer(turn, n):
        if n == 1:                         # the Employee tries to skip ahead to payment
            return json.dumps({'to': 'Finance', 'label': 'Paid', 'payload': 'pay me'})
        return first_option(turn, n)
    client = Scripted(answer)
    executor = ProtoGuardBuilder(load_workflow(FIXTURE)).chat_client(client).build_executor()
    workflow = af.WorkflowBuilder(start_executor=executor, output_executors=[executor]).build()
    _, result = outputs(asyncio.run(workflow.run('start')))
    assert result['outcome'] == 'complete'
    assert result['rejected'] == 1
    assert 'NOT delivered' in client.calls[1][-1][1]


def test_a_role_with_no_honest_message_stops_the_run_honestly():
    def answer(turn, n):
        if len(options(turn)) >= 2:       # the Manager's decision: approve, correct, or not decided
            return json.dumps({'blocked': 'the receipt is missing, so I cannot approve or correct the claim'})
        return first_option(turn, n)
    team = ProtoGuardBuilder(load_workflow(FIXTURE)).chat_client(Scripted(answer)).build()
    lines, result = outputs(asyncio.run(team.run('start')))
    assert result['outcome'] == 'unresolved'
    assert 'receipt is missing' in result['error']
    assert not any(': Paid(' in l for l in lines)


def test_each_role_can_be_its_own_agent_and_the_team_is_one_maf_agent():
    agents = {r: af.Agent(Scripted(first_option), name=r, instructions=f'You act as {r}.') for r in ('Employee', 'Manager', 'Finance')}
    team = ProtoGuardBuilder(load_workflow(FIXTURE)).participants(agents).build_agent()
    response = asyncio.run(team.run('start'))
    assert '"outcome": "complete"' in response.text


def test_roles_the_workflow_does_not_have_are_refused():
    with pytest.raises(ValueError, match='does not have'):
        ProtoGuardBuilder(load_workflow(FIXTURE)).participants({'Auditor': af.Agent(Scripted(first_option))}).build()


def test_replies_are_read_like_the_plugin_reads_them():
    text = 'Here: {"to": "Manager", "label": "Claim", "payload": {"amount": 120}} done'
    assert actions_in(text) == [{'to': 'Manager', 'label': 'Claim', 'payload': '{"amount":120}'}]
    assert blocked_in('{"blocked": true, "reason": "no receipt"}') == 'no receipt'
    s = new_session(load_workflow(FIXTURE).analysis, id='t')
    assert engine.send(s, 'Employee', 'Finance', 'Paid', 'x')['admitted'] is False


def test_the_runtime_runs_without_maf_on_any_backend():
    class Backend:
        async def open(self, role, system):
            class Chat:
                async def ask(self, text):
                    from protoguard_maf import Reply
                    return Reply(first_option(text, 0), {'input': 1, 'output': 1})
                async def close(self):
                    pass
            return Chat()
    s = new_session(load_workflow(FIXTURE).analysis, id='t')
    result = asyncio.run(run(s, Backend()))
    assert result['outcome'] == 'complete' and result['total']['input'] > 0
