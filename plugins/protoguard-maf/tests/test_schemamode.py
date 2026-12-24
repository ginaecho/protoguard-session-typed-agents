"""The schema form (schemamode.py): the role answers one JSON object the provider enforces, code routes it.
Offline, on the refund-approval fixture: the form a role is given, how its answer becomes the menu form's actions,
the honest stop, counted conditions, and the MAF client's strict response_format with its fallback."""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import Reply, facts, load_workflow, new_session, run, runtime, schemamode  # noqa: E402

FIXTURE = Path(__file__).parent / 'fixtures' / 'refund-approval--256cdd80'
MATERIAL = 'Order A-1: a kettle, 180 EUR, delivered 2026-10-01; it stopped working after a week.'
REQUEST = {'status': 'done', 'message': 'The kettle from order A-1 stopped working after a week; refund of 180 EUR asked.',
           'order_id': 'A-1', 'amount': 180, 'delivery_date': '2026-10-01'}


class Scripted:
    """Roles that answer from a queue and keep what they were asked, with the schema they were given."""

    def __init__(self, replies):
        self.replies = {role: list(items) for role, items in replies.items()}
        self.asked: list[tuple[str, str, dict | None]] = []

    async def open(self, role, system):
        queue, asked = self.replies.get(role, []), self.asked

        class Chat:
            async def ask(self, text, schema=None):
                asked.append((role, text, schema))
                a = queue.pop(0) if queue else {'status': 'cannot_yet', 'message': 'nothing scripted'}
                return Reply(a if isinstance(a, str) else json.dumps(a), {'input': 1, 'output': 1})

            async def close(self):
                pass
        return Chat()


def session():
    stored = load_workflow(FIXTURE)
    s = new_session(stored.analysis, id='schema', workflow=stored.id, task=stored.task)
    s.prompt_mode = 'schema'
    return s


def go(s, backend, **kw):
    return asyncio.run(run(s, backend, briefs={'Customer': {'material': MATERIAL}}, max_steps=40, **kw))


class TheForm(unittest.TestCase):
    def test_a_single_task_has_no_decision_and_every_field_is_required_and_nullable(self):
        s = session()
        f = schemamode.form(s, 'Customer', {})
        p = f.schema['properties']
        self.assertNotIn('decision', p)
        self.assertEqual(set(f.schema['required']), set(p))
        self.assertFalse(f.schema['additionalProperties'])
        self.assertEqual(p['status']['enum'], ['done', 'cannot_yet'])
        self.assertEqual(p['amount']['type'], ['number', 'null'])
        self.assertEqual(p['delivery_date']['type'], ['string', 'null'])
        turn = schemamode.turn(s, 'Customer', [], None, f)
        self.assertIn('YOUR TASK NOW', turn)
        self.assertNotIn('RefundRequest', turn)          # no label in what the role reads
        self.assertNotIn('"label"', turn)

    def test_a_decision_lists_only_the_cases_the_program_left_open(self):
        s = session()
        backend = Scripted({'Customer': [REQUEST], 'SupportAgent': [{'status': 'cannot_yet', 'reason': '', 'message': 'stop here'}]})
        go(s, backend)
        role, text, schema = next(x for x in backend.asked if x[0] == 'SupportAgent')
        # 180 EUR: the program closed "150 EUR or less"; the role chooses between the two cases left
        # null: no case chosen, only with "cannot_yet" (the stop of the decision itself)
        self.assertEqual(schema['properties']['decision']['enum'],
                         ['eligible and the amount is above 150 EUR', 'not eligible under the return policy', None])
        self.assertIn('reason', schema['properties'])
        self.assertNotIn('150 EUR or less', text)


class TheAnswer(unittest.TestCase):
    def test_a_decision_becomes_the_branch_with_its_reason_then_its_message(self):
        s = session()
        backend = Scripted({
            'Customer': [REQUEST],
            'SupportAgent': [{'status': 'done', 'decision': 'eligible and the amount is above 150 EUR',
                              'reason': 'within 14 days, defective', 'message': 'Please approve a refund of 180 EUR.', 'amount': 180}],
            'FinanceApprover': [{'status': 'done', 'decision': 'reject', 'reason': 'budget closed', 'message': 'Rejected: budget closed.',
                                 'amount': None}],
        })
        go(s, backend)
        sends = [(e['from'], e['label'], e['payload']) for e in s.log if e['kind'] == 'send']
        labels = [l for _, l, _ in sends]
        self.assertIn('EligibleAmountAbove150EUR', labels)
        self.assertIn('ApprovalRequest', labels)
        self.assertLess(labels.index('EligibleAmountAbove150EUR'), labels.index('ApprovalRequest'))
        notice = next(p for f, l, p in sends if l == 'EligibleAmountAbove150EUR')
        self.assertIn('chose the branch', notice)
        note = next(e for e in s.log if e['kind'] == 'send' and e['label'] == 'EligibleAmountAbove150EUR' and e.get('note'))
        self.assertEqual(note['note'], 'within 14 days, defective')
        req = facts.object_of(next(p for f, l, p in sends if l == 'ApprovalRequest'))
        self.assertEqual(req['amount'], 180)
        self.assertEqual(req['note'], 'Please approve a refund of 180 EUR.')

    def test_cannot_yet_takes_the_protocols_honest_path(self):
        s = session()
        backend = Scripted({'Customer': [{'status': 'cannot_yet', 'message': 'two amounts: 180 and 120 EUR', 'order_id': None,
                                          'amount': None, 'delivery_date': None}]})
        result = go(s, backend)
        self.assertEqual(result['outcome'], 'unresolved')
        self.assertIn('RefundRequestNotYet', [e['label'] for e in s.log if e['kind'] == 'send'])
        self.assertIn('two amounts', str(s.stop))

    def test_a_decision_outside_the_cases_is_asked_again_with_the_cases(self):
        s = session()
        backend = Scripted({'Customer': [REQUEST],
                            'SupportAgent': [{'status': 'done', 'decision': 'approve it', 'reason': '', 'message': 'x', 'amount': None},
                                             {'status': 'cannot_yet', 'reason': '', 'message': 'stop', 'amount': None}]})
        go(s, backend)
        texts = [t for r, t, _ in backend.asked if r == 'SupportAgent']
        self.assertTrue(texts[1].startswith('Your last answer was NOT delivered'))
        self.assertIn('"decision" must be one of', texts[1])

    def test_an_invented_value_is_refused_with_the_schema_forms_stop(self):
        s = session()
        bad = dict(REQUEST, amount=999)
        backend = Scripted({'Customer': [bad, {'status': 'cannot_yet', 'message': 'stop'}]})
        go(s, backend)
        second = [t for r, t, _ in backend.asked if r == 'Customer'][1]
        self.assertIn('is not a figure in your material', second)
        self.assertIn('"status" to "cannot_yet"', second)
        self.assertNotIn('{"blocked"', second)

    def test_not_supplied_for_a_null_field_that_may_be_missing(self):
        s = session()
        s.facts['RefundRequest']['delivery_date']['may_be_missing'] = True
        f = schemamode.form(s, 'Customer', {})
        res = schemamode.resolve(s, 'Customer', json.dumps(dict(REQUEST, delivery_date=None)), f)
        self.assertEqual(facts.object_of(res.actions[0]['payload'])['delivery_date'], facts.MISSING)


class CountedConditions(unittest.TestCase):
    def test_times_sent_counts_the_ledger_and_starts_at_zero(self):
        log = [{'kind': 'send', 'label': 'RevisedDraft'}, {'kind': 'deliver'}, {'kind': 'send', 'label': 'RevisedDraft'}]
        self.assertEqual(facts.times_sent(log, ['RevisedDraft', 'Draft']), {'RevisedDraft.times_sent': 2, 'Draft.times_sent': 0})
        self.assertIs(facts.evaluate('RevisedDraft.times_sent >= 2', facts.times_sent(log[:1], ['RevisedDraft'])), False)
        self.assertIs(facts.evaluate('RevisedDraft.times_sent >= 2', facts.times_sent(log, ['RevisedDraft'])), True)

    def test_a_counted_condition_closes_its_branch_until_the_count_is_reached(self):
        s = session()
        s.conditions['Reject'] = 'Approve.times_sent >= 1'          # an artificial count: reject only after an approval
        s.log.append({'kind': 'send', 'step': 0, 'from': 'X', 'to': 'Y', 'label': 'Other', 'payload': ''})
        self.assertIs(facts.evaluate(s.conditions['Reject'], runtime.values_for(s, 'FinanceApprover')), False)


class TheMafClient(unittest.TestCase):
    def test_the_schema_goes_as_a_strict_response_format_and_falls_back_to_text(self):
        from protoguard_maf.maf import MafRoles

        class Agent:
            def __init__(self, refuse):
                self.refuse, self.calls = refuse, []

            async def run(self, messages, session=None, options=None):
                self.calls.append((messages[-1].text, options))
                if options and self.refuse:
                    raise ValueError("Invalid parameter: 'response_format' of type 'json_schema' is not supported with this model")

                class R:
                    text, usage_details = '{"status": "done", "message": "ok"}', {}
                return R()

        schema = {'type': 'object', 'properties': {'status': {'type': 'string', 'enum': ['done', 'cannot_yet']},
                                                   'message': {'type': 'string'}},
                  'required': ['status', 'message'], 'additionalProperties': False}
        for refuse in (False, True):
            agent = Agent(refuse)
            chat = asyncio.run(MafRoles({'A': agent}).open('A', 'system'))
            asyncio.run(chat.ask('turn', schema=schema))
            asyncio.run(chat.ask('turn 2', schema=schema))
            with self.subTest(refuse=refuse):
                if not refuse:
                    self.assertEqual(agent.calls[0][1], {'response_format': schema})
                    self.assertEqual(len(agent.calls), 2)
                else:
                    # refused once: the form goes as a line of text from then on, without asking for the schema again
                    self.assertEqual([c[1] for c in agent.calls], [{'response_format': schema}, None, None])
                    self.assertIn('Answer with this JSON object only', agent.calls[1][0])
                    self.assertIn('"status": "done" | "cannot_yet"', agent.calls[2][0])


if __name__ == '__main__':
    unittest.main()
