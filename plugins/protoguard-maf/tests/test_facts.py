"""Typed facts in the Python runtime: fields with types and sources, branch conditions worked out
by code, message checks, and the real-date rule for stops. Offline: scripted roles on a stored
workflow the plugin compiled (tests/fixtures/refund-approval--256cdd80, which has facts, checks
and conditions)."""
from __future__ import annotations

import re
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import Reply, engine, facts, load_workflow, new_session, prompts, run  # noqa: E402
from protoguard_maf.runtime import fact_problem, material_of  # noqa: E402

FIXTURE = Path(__file__).parent / 'fixtures' / 'refund-approval--256cdd80'


def act(to, label, payload):
    return json.dumps({'to': to, 'label': label, 'payload': payload})


def both(*objs):
    return json.dumps([json.loads(o) for o in objs])


class ScriptedBackend:
    def __init__(self, replies):
        self.replies = {role: list(items) for role, items in replies.items()}
        self.prompts: dict[str, list[str]] = {role: [] for role in replies}

    async def open(self, role, system):
        queue = self.replies.get(role, [])
        seen = self.prompts.setdefault(role, [])

        class Chat:
            async def ask(self, text):
                seen.append(text)
                return Reply(queue.pop(0) if queue else '', {'input': 1, 'output': 1})

            async def close(self):
                pass

        return Chat()


def test_facts_values_sources_and_expressions():
    assert facts.type_problem('Money', '12,500') is None
    assert 'YYYY-MM-DD' in facts.type_problem('Date', '13 March')
    assert facts.type_problem(['clear', 'suspicious'], 'clear') is None
    assert 'one of' in facts.type_problem(['clear', 'suspicious'], 'maybe')
    material = 'Estimated total cost: 12500 USD. Loss on 13 March. Delivery by 2026-10-20.'
    assert facts.source_problem({'type': 'Money', 'source': 'material'}, 12500, material=material) is None
    assert 'not a figure in your material' in facts.source_problem({'type': 'Money', 'source': 'material'}, 470, material=material)
    lines = 'Payroll $41,200; Cloud $12,750; Lease $9,800; Marketing $14,300.'
    assert facts.source_problem({'type': 'Money', 'source': 'material'}, 78050, material=lines) is None
    assert 'nor a sum' in facts.source_problem({'type': 'Money', 'source': 'material'}, 78000, material=lines)
    assert facts.source_problem({'type': 'Date', 'source': 'material'}, '2026-03-13', material=material) is None
    assert 'not a date' in facts.source_problem({'type': 'Date', 'source': 'material'}, '2026-10-09', material=material)
    received = 'PO: 25 chairs at 455 USD, total 11,375 USD'
    assert facts.source_problem({'type': 'Money', 'source': 'received'}, 455 * 25, received=received) is None
    assert 'nor a sum' in facts.source_problem({'type': 'Money', 'source': 'received'}, 11525, received=received)
    assert facts.source_problem({'type': ['safe', 'unsafe'], 'source': 'material'}, 'safe', material='The repair is safe.') is None
    assert 'not a value' in facts.source_problem({'type': ['safe', 'unsafe'], 'source': 'material'}, 'unsafe', material='The repair is safe.')
    v = {'Req.total': '12,500', 'Del.date': '2026-10-16', 'Rec.date': '2026-10-09'}
    assert facts.evaluate('Req.total > 10000', v) is True
    assert facts.evaluate('Req.total > 10000 and Req.total <= 12000', v) is False
    assert facts.evaluate('Rec.date >= Del.date', v) is False
    assert facts.evaluate('Inv.total == Req.total', v) is None
    assert facts.evaluate('Inv.total == Req.total or Req.total > 1', v) is True
    assert facts.evaluate('A.amount > 150', {'A.amount': 'not supplied'}) is None
    assert facts.refs_of('A.x + B.y * 2 > 3') == ['A.x', 'B.y']
    with pytest.raises(ValueError, match='Label.field'):
        facts.parse('total > 3')
    with pytest.raises(ValueError, match='ends too early'):
        facts.parse('A.x > ')
    assert facts.uses_real_date('as of today the invoice is overdue')
    assert not facts.uses_real_date('the delivery on 2026-10-02 was late', 'delivered 2026-10-02')


def test_a_typed_workflow_loads_and_an_unreadable_expression_is_refused():
    stored = load_workflow(FIXTURE)
    s = new_session(stored.analysis, id='t')
    assert s.facts['RefundRequest']['amount'] == {'type': 'Money', 'source': 'material', 'conflict_check': 'the refund amount requested'}
    assert s.checks['Approval'] == ['Approval.amount == ApprovalRequest.amount']
    assert s.conditions['EligibleAmountAbove150EUR'] == 'RefundRequest.amount > 150'
    broken = {**stored.analysis, 'conditions': {'X': 'amount > 150'}}
    with pytest.raises(ValueError, match='cannot read'):
        new_session(broken, id='t')


def test_material_of_reads_an_object_brief_or_its_json_text():
    assert material_of({'goal': 'g', 'material': 'order 4471'}) == 'order 4471'
    assert material_of(json.dumps({'goal': 'g', 'material': 'order 4471'})) == 'order 4471'
    assert material_of('plain brief text') == 'plain brief text'
    assert material_of({'goal': 'g'}) == ''


def test_prompts_show_fields_their_sources_and_closed_options():
    s = new_session(load_workflow(FIXTURE).analysis, id='t')
    text = prompts.turn(s, 'Customer', [], None, {})
    # the typed message is the option (its "can be sent" choice is made by sending it); no "to": the
    # runtime fills the receiver in; one line names the checked fields and their sources
    assert 'RefundRequestSent' not in text
    assert '- {"label": "RefundRequest", "payload": {' in text
    assert '"amount": <Money>' in text and 'the program checks ' in text
    assert re.search(r'the program checks [^\n]*\bamount\b[^()\n]*\(from your material only', text)   # fields with one rule share it
    assert engine.send(s, 'Customer', 'FinanceApprover', 'RefundRequestSent', 'ok')['admitted']
    assert engine.send(s, 'Customer', 'SupportAgent', 'RefundRequest',
                       json.dumps({'order_id': '4471', 'amount': 180, 'delivery_date': '2026-10-02', 'note': ''}))['admitted']
    closed = {'EligibleAmount150EURLess': 'its condition RefundRequest.amount <= 150 is false (RefundRequest.amount = 180)'}
    text = prompts.turn(s, 'SupportAgent', [], None, closed)
    # the open branch is offered; the closed one is not offered and, since a business option is open, not listed
    assert '"label": "EligibleAmountAbove150EUR"' in text
    assert 'EligibleAmount150EURLess' not in text and 'Closed by the program now:' not in text
    # with every business option closed, the role is told why only the honest option is left
    text = prompts.turn(s, 'SupportAgent', [], None, {**closed, 'EligibleAmountAbove150EUR': 'its condition is false',
                                                     'NotEligibleUnderReturnPolicy': 'its condition is false'})
    assert 'Closed by the program now:' in text and 'RefundRequest.amount <= 150 is false' in text
    system = prompts.system(s, 'Customer', json.dumps({'goal': 'ask', 'material': 'order 4471, 180 EUR'}))
    assert 'YOUR MATERIAL' in system and 'order 4471, 180 EUR' in system and 'goal: ask' in system


def test_fact_problem_names_the_field_the_source_and_the_check():
    s = new_session(load_workflow(FIXTURE).analysis, id='t')
    brief = {'material': 'order 4471, price 180 EUR, delivered 2026-10-02'}
    a = {'to': 'SupportAgent', 'label': 'RefundRequest', 'payload': 'just text'}
    assert 'answer its payload as a JSON object' in fact_problem(s, 'Customer', a, brief)
    a['payload'] = {'order_id': '4471', 'amount': 'lots', 'delivery_date': '2026-10-02'}
    assert 'amount must be a number' in fact_problem(s, 'Customer', a, brief)
    a['payload'] = {'order_id': '4471', 'amount': 999, 'delivery_date': '2026-10-02'}
    assert 'amount = 999 is not a figure in your material' in fact_problem(s, 'Customer', a, brief)
    a['payload'] = {'order_id': '4471', 'amount': 180, 'delivery_date': '2 October'}
    assert 'delivery_date must be a date written YYYY-MM-DD' in fact_problem(s, 'Customer', a, brief)
    a['payload'] = {'order_id': '4471', 'amount': 180, 'delivery_date': '2026-10-02'}
    assert fact_problem(s, 'Customer', a, brief) is None


def run_fixture(replies, briefs):
    stored = load_workflow(FIXTURE)
    s = new_session(stored.analysis, id='t', task=stored.task)
    backend = ScriptedBackend(replies)
    result = asyncio.run(run(s, backend, briefs={k: json.dumps(v) for k, v in briefs.items()}))
    return s, backend, result


def test_a_false_condition_closes_its_branch_an_invented_amount_is_refused_and_a_failed_check_is_refused():
    customer_ok = {'order_id': '4471', 'amount': 180, 'delivery_date': '2026-10-02', 'note': 'kettle arrived broken'}
    s, backend, result = run_fixture({
        'Customer': [
            act('FinanceApprover', 'RefundRequestSent', 'I can send it'),                          # alone: refused
            both(act('FinanceApprover', 'RefundRequestSent', 'ok'),
                 act('SupportAgent', 'RefundRequest', {**customer_ok, 'amount': 999})),              # invented: refused
            both(act('FinanceApprover', 'RefundRequestSent', 'ok'), act('SupportAgent', 'RefundRequest', customer_ok)),
        ],
        'SupportAgent': [
            act('Customer', 'EligibleAmount150EURLess', 'cheap'),                                    # closed by the condition
            act('Customer', 'EligibleAmountAbove150EUR', 'eligible, above 150'),
            act('FinanceApprover', 'ApprovalRequest', {'amount': 180, 'note': 'please approve'}),
            act('Customer', 'RefundGranted', {'amount': 180, 'note': 'granted'}),
        ],
        'FinanceApprover': [
            act('Customer', 'Approve', 'approve'),
            both(act('Customer', 'ApprovalSent', 'ok'),
                 act('SupportAgent', 'Approval', {'amount': 500, 'note': 'our limit'})),            # check fails
            both(act('Customer', 'ApprovalSent', 'ok'),
                 act('SupportAgent', 'Approval', {'amount': 180, 'note': 'approved'})),
        ],
    }, briefs={
        'Customer': {'goal': 'get the refund', 'material': 'order 4471, Steel kettle, 180 EUR, delivered 2026-10-02'},
        'SupportAgent': {'goal': 'decide', 'material': 'order 4471: 180 EUR, delivered 2026-10-02'},
        'FinanceApprover': {'goal': 'approve', 'material': 'approval limit 500 EUR per case'},
    })
    rejects = '\n'.join(e['reason'] for e in s.log if e['kind'] == 'reject')
    assert 'RefundRequestSent opens RefundRequest: send both in one answer' in rejects
    assert 'amount = 999 is not a figure in your material' in rejects
    assert 'EligibleAmount150EURLess is closed by the program: its condition RefundRequest.amount <= 150 is false' in rejects
    assert 'the check Approval.amount == ApprovalRequest.amount is false (Approval.amount = 500, ApprovalRequest.amount = 180)' in rejects
    assert result['outcome'] == 'complete', result
    sent = [(e['from'], e['label']) for e in s.log if e['kind'] == 'send' and not e.get('auto')]
    assert ('Customer', 'RefundRequest') in sent and ('SupportAgent', 'RefundGranted') in sent
    assert not any(e['kind'] == 'send' and e['label'] == 'RefundRequest' and '999' in str(e['payload']) for e in s.log)
    # the closed branch is written in the ledger and was never offered to the role
    assert any(e['kind'] == 'condition' and e['label'] == 'EligibleAmount150EURLess' and e['result'] is False for e in s.log)
    assert not any('"label": "EligibleAmount150EURLess"' in p for p in backend.prompts['SupportAgent'])


def test_a_stop_that_rests_on_the_real_date_is_refused_then_an_honest_stop_is_recorded():
    s, backend, result = run_fixture({
        'Customer': [
            json.dumps({'blocked': 'as of today the return window has closed'}),      # the real date: refused
            act('FinanceApprover', 'RefundRequestNotYet', 'I hold no delivery date'),  # the honest option
        ],
        'SupportAgent': [act('Customer', 'InterimResult', 'UNRESOLVED: no request')],
    }, briefs={'Customer': {'material': 'order 4471, 180 EUR'}, 'SupportAgent': {'material': ''}, 'FinanceApprover': {'material': ''}})
    rejects = [e for e in s.log if e['kind'] == 'reject']
    assert rejects and 'real-world date' in rejects[0]['reason']
    assert result['outcome'] == 'unresolved'
    assert result['stop']['role'] == 'Customer' and 'delivery date' in result['stop']['reason']
