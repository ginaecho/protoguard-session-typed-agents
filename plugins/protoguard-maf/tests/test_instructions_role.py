"""Agents that already exist in Foundry (FoundryAgent) sit on a client that takes system messages out
and does not send them (agent_framework 1.13). ProtoGuard's brief and contract must still reach the
role, so for such agents they go as the first user turn; other agents get them as a system message."""
from __future__ import annotations

import asyncio

import agent_framework as af
import pytest

from protoguard_maf import ProtoGuardBuilder, load_workflow
from protoguard_maf.maf import AS_USER_TURN, MafRoles, drops_system_messages
from test_protoguard_maf import FIXTURE, Scripted, first_option


class FoundryLike(Scripted):
    """A client with the Foundry agent client's tell-tale: it would drop system messages."""

    def _prepare_messages_for_azure_ai(self, messages):
        return [m for m in messages if m.role not in ('system', 'developer')], None


def roles_sent(client: Scripted) -> list[str]:
    return [role for role, _ in client.calls[0]]


def test_the_brief_goes_as_a_user_turn_only_to_agents_whose_client_drops_system_messages():
    plain, foundry = Scripted(first_option), FoundryLike(first_option)
    agents = {'Employee': af.Agent(plain, name='Employee'), 'Manager': af.Agent(foundry, name='Manager'),
              'Finance': af.Agent(plain, name='Finance')}
    assert not drops_system_messages(agents['Employee']) and drops_system_messages(agents['Manager'])

    team = ProtoGuardBuilder(load_workflow(FIXTURE)).participants(agents).briefs({'Manager': 'approve up to 500'}).build()
    result = asyncio.run(team.run('start'))
    assert 'complete' in result.get_outputs()[-1]
    assert roles_sent(plain) == ['system', 'user']
    assert roles_sent(foundry) == ['user', 'user']
    first_turn = foundry.calls[0][0][1]
    assert first_turn.startswith(AS_USER_TURN) and 'approve up to 500' in first_turn
    for call in foundry.calls:          # never a system message; the instruction turn is sent once and stays in the history
        assert 'system' not in [role for role, _ in call]
        assert sum(text.startswith(AS_USER_TURN) for _, text in call) == 1


def test_the_builder_can_force_the_role():
    foundry = FoundryLike(first_option)
    agents = {r: af.Agent(foundry, name=r) for r in ('Employee', 'Manager', 'Finance')}
    team = ProtoGuardBuilder(load_workflow(FIXTURE)).participants(agents).instructions_role('system').build()
    asyncio.run(team.run('start'))
    assert roles_sent(foundry) == ['system', 'user']
    with pytest.raises(ValueError, match="instructions_role must be"):
        MafRoles(agents, instructions_role='developer')
