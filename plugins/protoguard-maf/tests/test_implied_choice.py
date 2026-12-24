"""A typed message sent without its "can be sent" choice makes that choice (runtime.implied_choice),
and a branch choice needs no receiver (runtime.resolve_to). Offline, on the refund-approval fixture."""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import Reply, load_workflow, new_session, run  # noqa: E402
from protoguard_maf import runtime  # noqa: E402

FIXTURE = Path(__file__).parent / 'fixtures' / 'refund-approval--256cdd80'
MATERIAL = 'Order A-1: a kettle, 180 EUR, delivered 2026-10-01; it stopped working after a week.'
REQUEST = {'label': 'RefundRequest', 'payload': {'order_id': 'A-1', 'amount': '180 EUR', 'delivery_date': '2026-10-01',
                                                  'note': 'The kettle from order A-1 stopped working after a week; refund of 180 EUR asked.'}}


class Scripted:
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


def session():
    stored = load_workflow(FIXTURE)
    return new_session(stored.analysis, id='implied', workflow=stored.id, task=stored.task)


class ImpliedChoice(unittest.TestCase):
    def test_message_alone_is_admitted_after_its_choice(self):
        s = session()
        asyncio.run(run(s, Scripted({'Customer': [json.dumps(REQUEST)]}), briefs={'Customer': MATERIAL}, max_steps=4))
        sends = [e for e in s.log if e['kind'] == 'send' and e['from'] == 'Customer']
        labels = [e['label'] for e in sends]
        self.assertIn('RefundRequestSent', labels)
        self.assertIn('RefundRequest', labels)
        self.assertLess(labels.index('RefundRequestSent'), labels.index('RefundRequest'))
        self.assertEqual([e for e in s.log if e['kind'] == 'reject'], [])
        self.assertEqual(s.turns[0]['rejected'], None)

    def test_choice_without_receiver_is_resolved(self):
        s = session()
        a = runtime.resolve_to(s, 'Customer', {'label': 'RefundRequestSent', 'payload': 'the request is ready'})
        self.assertTrue(a.get('to'))

    def test_implied_choice_is_none_when_the_message_is_allowed_or_no_choice_opens_it(self):
        s = session()
        self.assertIsNotNone(runtime.implied_choice(s, 'Customer', {'label': 'RefundRequest', 'to': 'SupportAgent'}))
        self.assertIsNone(runtime.implied_choice(s, 'Customer', {'label': 'RefundRequestSent', 'to': 'SupportAgent'}))
        self.assertIsNone(runtime.implied_choice(s, 'SupportAgent', {'label': 'Approval', 'to': 'Customer'}))


if __name__ == '__main__':
    unittest.main()
