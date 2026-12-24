"""The bounded redo on the Python runtime: a Manager that cannot
decide asks the Employee for the expense again (the program sends the request), at most twice, then stops honestly;
a redo branch that asks a role other than the one that fed the decider is closed (runtime.redo_closed). Offline, on
the redo-expense fixture (compiled by the plugin with the default redo of 2 rounds)."""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import Reply, load_workflow, new_session, run  # noqa: E402
from protoguard_maf import engine, runtime  # noqa: E402

FIXTURE = Path(__file__).parent / 'fixtures' / 'redo-expense--5094cdc0'
MATERIAL = 'Expense: 960 USD, hotel.'


class Scripted:
    def __init__(self, replies):
        self.replies = {role: list(items) for role, items in replies.items()}

    async def open(self, role, system):
        queue = self.replies.get(role, [])

        class Chat:
            async def ask(self, text):
                item = queue.pop(0) if queue else ''
                return Reply(item() if callable(item) else item, {'input': 1, 'output': 1})

            async def close(self):
                pass

        return Chat()


def session():
    stored = load_workflow(FIXTURE)
    return new_session(stored.analysis, id='redo', workflow=stored.id, task=stored.task)


def open_label(s, role, pred):
    return next(a for a in engine.allowed_sends(s, role) if pred((s.notices or {}).get(a['label']) or {}))


def sent(s):
    return [e['label'] for e in s.log if e['kind'] == 'send' and e['label'] not in s.notices]


EXPENSE = json.dumps({'label': 'Expense', 'to': 'Manager', 'payload': {'amount': 960, 'note': 'hotel'}})
AGAIN = json.dumps({'label': 'ExpenseRechecked', 'to': 'Manager', 'payload': {'amount': 960, 'note': 'hotel, receipt attached'}})


class Redo(unittest.TestCase):
    def test_the_fixture_has_two_rounds_and_a_plain_stop(self):
        s = session()
        redo = sorted((n['redo']['round'], n['redo']['from'], n['redo']['label']) for n in s.notices.values() if n.get('redo'))
        self.assertEqual(redo, [(1, 'Employee', 'Expense'), (2, 'Employee', 'Expense')])
        self.assertEqual(s.restatements, {'ExpenseRechecked': 'Expense'})

    def test_asked_again_the_manager_decides_and_the_expense_is_paid(self):
        s = session()

        def not_decided():
            a = open_label(s, 'Manager', lambda n: bool(n.get('redo')))
            return json.dumps({'label': a['label'], 'to': a['to'], 'payload': 'the receipt is missing'})

        def approve():
            a = open_label(s, 'Manager', lambda n: n.get('when') == 'approves')
            return json.dumps([{'label': a['label'], 'to': a['to'], 'payload': 'receipt attached now'},
                               {'label': 'ManagerApproval', 'to': 'Finance', 'payload': 'approved 960'}])
        result = asyncio.run(run(s, Scripted({
            'Employee': [EXPENSE, AGAIN], 'Manager': [not_decided, approve],
            'Finance': [json.dumps({'label': 'Paid', 'to': 'Employee', 'payload': 'paid 960'})]}),
            briefs={'Employee': MATERIAL}, max_steps=40))
        self.assertEqual(result['outcome'], 'complete', result.get('error'))
        self.assertEqual(sent(s), ['Expense', 'RecheckExpense', 'ExpenseRechecked', 'ManagerApproval', 'Paid'])

    def test_after_two_rounds_the_decision_stops_honestly(self):
        s = session()

        def not_decided():
            a = open_label(s, 'Manager', lambda n: n.get('kind') == 'not_decided')
            return json.dumps({'label': a['label'], 'to': a['to'], 'payload': 'still no receipt'})
        result = asyncio.run(run(s, Scripted({
            'Employee': [EXPENSE, AGAIN, AGAIN], 'Manager': [not_decided, not_decided, not_decided],
            'Finance': [json.dumps({'label': 'InterimResult', 'to': 'Employee', 'payload': 'UNRESOLVED: the Manager could not decide'})]}),
            briefs={'Employee': MATERIAL}, max_steps=60))
        self.assertEqual(result['outcome'], 'unresolved', result.get('error'))
        self.assertEqual(sent(s).count('RecheckExpense'), 2)
        self.assertNotIn('ManagerApproval', sent(s))

    def test_a_redo_that_asks_another_role_than_the_feeder_is_closed(self):
        s = session()
        label = next(l for l, n in s.notices.items() if (n.get('redo') or {}).get('round') == 1)
        self.assertIsNone(runtime.redo_closed(s, 'Manager', label))     # nothing fed yet: left open
        s.log.append({'kind': 'send', 'from': 'Finance', 'to': 'Manager', 'label': 'Paid', 'step': 1})
        self.assertIn('is Paid from Finance', runtime.redo_closed(s, 'Manager', label))
        s.log.append({'kind': 'send', 'from': 'Employee', 'to': 'Manager', 'label': 'ExpenseRechecked', 'step': 2})
        self.assertIsNone(runtime.redo_closed(s, 'Manager', label))     # a restatement of Expense is Expense


if __name__ == '__main__':
    unittest.main()


def test_the_fallback_stop_is_closed_while_a_redo_fits(monkeypatch):
    # beside the redo branches the compiler keeps a plain stop for the paths with no one to ask ("fallback"); the
    # runtime closes it when a redo branch fits the ledger, and opens it when none does (the plugin's closedFor)
    from types import SimpleNamespace
    s = SimpleNamespace(notices={'NotDecided1': {'kind': 'not_decided', 'redo': {'from': 'Writer', 'label': 'Draft'}},
                                 'NotDecided2': {'kind': 'not_decided', 'fallback': True}},
                        relays={}, restatements={}, conditions={}, log=[])
    sends = [{'to': 'Writer', 'label': 'NotDecided1'}, {'to': 'Writer', 'label': 'NotDecided2'}]
    monkeypatch.setattr(engine, 'allowed_sends', lambda _s, _r: sends)
    s.log = [{'kind': 'send', 'from': 'Writer', 'to': 'Editor', 'label': 'Draft', 'payload': 'x', 'step': 1}]
    assert runtime.closed_for(s, 'Editor') == {'NotDecided2': 'a redo fits the ledger: ask again first'}
    s.log = [{'kind': 'send', 'from': 'Legal', 'to': 'Editor', 'label': 'Clearance', 'payload': 'x', 'step': 1}]
    closed = runtime.closed_for(s, 'Editor')
    assert 'NotDecided1' in closed and 'NotDecided2' not in closed
