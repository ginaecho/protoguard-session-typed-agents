"""Offline public-engine and runtime contract regressions."""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import Reply, engine, load_workflow, new_session, run


def analysis(messages):
    end = str(len(messages))
    machines = {}
    for role, peer, direction in (('A', 'B', 'send'), ('B', 'A', 'receive')):
        machines[role] = {'initial': '0', 'states': [str(i) for i in range(len(messages) + 1)],
                          'accepting': [end], 'transitions': [
                              {'src': str(i), 'dst': str(i + 1), 'dir': direction, 'peer': peer,
                               'label': label, 'payload': payload}
                              for i, (label, payload) in enumerate(messages)]}
    return {'protocol': 'Contract', 'roles': ['A', 'B'], 'efsms': machines, 'projections': {}}


class ScriptedBackend:
    def __init__(self, replies):
        self.replies = {role: list(items) for role, items in replies.items()}

    async def open(self, role, system):
        queue = self.replies.get(role, [])

        class Chat:
            async def ask(self, text):
                return Reply(queue.pop(0) if queue else '', {'input': 1, 'output': 1})

            async def close(self):
                pass

        return Chat()


class ContractTests(unittest.TestCase):
    def test_named_payload_fields_enforce_numeric_boolean_and_required_fields(self):
        cases = [
            ('x: Int, note: String', {'x': 'bad'}, False),
            ('x: Int, note: String', {}, False),
            ('x: Int, note: String', {'x': 1.5}, False),
            ('x: Int, note: String', {'x': True}, False),
            ('x: Int, note: String', {'x': 2}, True),
            ('amount: Double, note: String', {'amount': 'USD 6,800.00'}, True),
            ('amount: Double, note: String', {'amount': 'Infinity'}, False),
            ('ok: Bool, note: String', {'ok': 'yes'}, False),
            ('ok: Bool, note: String', {'ok': True}, True),
            ('ok: Bool, note: String', {'ok': False}, True),
        ]
        for declaration, payload, expected in cases:
            with self.subTest(declaration=declaration, payload=payload):
                s = new_session(analysis([('Fact', declaration)]), id='test')
                self.assertEqual(engine.send(s, 'A', 'B', 'Fact', json.dumps(payload))['admitted'], expected)

    def test_typed_fact_metadata_loads_and_an_unreadable_expression_is_refused(self):
        folder = Path(__file__).parent / ('.contract-store-' + uuid.uuid4().hex)
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder)
        data = {**analysis([('Fact', 'x: Int, note: String')]),
                'facts': {'Fact': {'x': {'type': 'Int', 'source': 'material'}}},
                'checks': {'Fact': ['Fact.x < 10']}, 'conditions': {'Fact': 'Fact.x < 10'}}
        (folder / 'analysis.json').write_text(json.dumps(data), encoding='utf-8')
        s = new_session(load_workflow(folder).analysis, id='test')
        self.assertEqual(s.checks, {'Fact': ['Fact.x < 10']})
        self.assertEqual(s.conditions, {'Fact': 'Fact.x < 10'})
        for key, value in [('checks', {'Fact': ['x < 10']}), ('conditions', {'Fact': 'Fact.x <'})]:
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, 'cannot read'):
                    new_session({**data, key: value}, id='test')

    def test_step_limit_caps_batch_automatic_and_parallel_admissions(self):
        data = analysis([('First', 'content: String'), ('Second', 'content: String')])
        actions = json.dumps([{'to': 'B', 'label': label, 'payload': 'x'} for label in ('First', 'Second')])
        automatic = {**data, 'notices': {'First': {'when': 'selected'}, 'Second': {'when': 'selected'}}}
        parallel = analysis([('First', 'content: String')])
        parallel['roles'] += ['C', 'D']
        parallel['efsms']['C'] = {**parallel['efsms']['A'], 'transitions': [
            {**t, 'peer': 'D'} for t in parallel['efsms']['A']['transitions']]}
        parallel['efsms']['D'] = {**parallel['efsms']['B'], 'transitions': [
            {**t, 'peer': 'C'} for t in parallel['efsms']['B']['transitions']]}
        cases = [('batch', data, {'A': [actions]}), ('automatic', automatic, {}),
                 ('parallel', parallel, {'A': [json.dumps({'to': 'B', 'label': 'First', 'payload': 'x'})],
                                         'C': [json.dumps({'to': 'D', 'label': 'First', 'payload': 'x'})]})]
        for name, contract, replies in cases:
            with self.subTest(path=name):
                s = new_session(contract, id='test')
                result = asyncio.run(run(s, ScriptedBackend(replies), max_steps=1))
                self.assertEqual(s.step, 1)
                self.assertEqual(len([e for e in s.log if e['kind'] == 'send']), 1)
                self.assertEqual(result['outcome'], 'step_limit')
        s = new_session(analysis([('First', 'content: String')]), id='complete-at-cap')
        backend = ScriptedBackend({'A': [json.dumps({'to': 'B', 'label': 'First', 'payload': 'x'})]})
        self.assertEqual(asyncio.run(run(s, backend, max_steps=1))['outcome'], 'complete')

    def test_invalid_step_limits_fail_before_any_role_runs(self):
        for limit in (0, -1, 1.5, True):
            with self.subTest(limit=limit):
                s = new_session(analysis([('First', 'content: String')]), id='invalid-cap')
                with self.assertRaisesRegex(ValueError, 'positive whole number'):
                    asyncio.run(run(s, ScriptedBackend({}), max_steps=limit))


if __name__ == '__main__':
    unittest.main()
