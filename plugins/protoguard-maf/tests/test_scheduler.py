"""The scheduler's limits on the Python runtime (the plugin's tests/scheduler.test.js): a role that
gives no admissible answer after its retries, or no answer in time, is not left in a dead end. The program takes the
protocol's honest move for it, the stop reaches the final recipient, and the ledger records the step, the role, its
state and the cause. Offline, on the redo-expense fixture."""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import Reply, load_workflow, new_session, run  # noqa: E402

FIXTURE = Path(__file__).parent / 'fixtures' / 'redo-expense--5094cdc0'
EXPENSE = json.dumps({'label': 'Expense', 'to': 'Manager', 'payload': {'amount': 960, 'note': 'hotel'}})
AGAIN = json.dumps({'label': 'ExpenseRechecked', 'to': 'Manager', 'payload': {'amount': 960, 'note': 'hotel'}})


class Backend:
    def __init__(self, replies, hang=()):
        self.replies = {role: list(items) for role, items in replies.items()}
        self.hang = set(hang)

    async def open(self, role, system):
        queue = self.replies.get(role, [])
        hang = role in self.hang

        class Chat:
            async def ask(self, text, schema=None):
                if hang:
                    await asyncio.sleep(3600)
                item = queue.pop(0) if queue else ''
                return Reply(item() if callable(item) else item, {'input': 1, 'output': 1})

            async def close(self):
                pass

        return Chat()


def session():
    stored = load_workflow(FIXTURE)
    return new_session(stored.analysis, id='sched', workflow=stored.id, task=stored.task)


def interim(s):
    return next(iter(s.stop_marks))


class Scheduler(unittest.TestCase):
    def test_no_admissible_answer_takes_the_honest_move_and_records_the_step(self):
        s = session()
        backend = Backend({
            'Employee': [EXPENSE, AGAIN, AGAIN],
            'Manager': [json.dumps({'label': 'Paid', 'to': 'Employee', 'payload': 'not mine'})] * 12,
            'Finance': [lambda: json.dumps({'label': interim(s), 'to': 'Employee', 'payload': 'UNRESOLVED'})] * 3,
        })
        result = asyncio.run(run(s, backend, briefs={'Employee': 'Expense: 960 USD.'}))
        self.assertNotEqual(result['outcome'], 'role_failed', result)
        ends = [e for e in s.log if e['kind'] == 'timeout']
        # every ended turn is the Manager's, each taken honestly: two redo rounds, then the plain stop
        self.assertEqual([(t['role'], t['handled']) for t in ends], [('Manager', 'honest')] * 3)
        self.assertIn('no admissible message after 4 tries', ends[0]['cause'])
        self.assertIsInstance(ends[0]['step'], int)
        self.assertEqual(result['outcome'], 'unresolved', result)

    def test_no_answer_in_time_ends_the_turn_honestly(self):
        s = session()
        backend = Backend({'Employee': [EXPENSE, AGAIN, AGAIN],
                           'Finance': [lambda: json.dumps({'label': interim(s), 'to': 'Employee', 'payload': 'UNRESOLVED'})] * 3},
                          hang={'Manager'})
        result = asyncio.run(run(s, backend, briefs={'Employee': 'Expense: 960 USD.'}, turn_timeout=0.2))
        self.assertNotEqual(result['outcome'], 'role_failed', result)
        ends = [e for e in s.log if e['kind'] == 'timeout']
        self.assertTrue(ends and all(t['role'] == 'Manager' and t['handled'] == 'honest' for t in ends), ends)
        self.assertIn('no answer within', ends[0]['cause'])
        self.assertEqual(result['outcome'], 'unresolved', result)


if __name__ == '__main__':
    unittest.main()
