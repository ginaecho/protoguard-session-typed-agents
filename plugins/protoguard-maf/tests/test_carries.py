"""A message that carries another gets it attached by the program, word for word (as the plugin's engine)."""
from protoguard_maf import engine


def fsm(transitions):
    states = sorted({t['src'] for t in transitions} | {t['dst'] for t in transitions})
    return {'initial': '0', 'accepting': [states[-1]], 'transitions': transitions}


def t(src, dst, d, peer, label):
    return {'src': src, 'dst': dst, 'dir': d, 'peer': peer, 'label': label, 'payload': ''}


def test_carried_plan_and_newest_code_are_attached():
    efsms = {
        'P': fsm([t('0', '1', 'send', 'C', 'Plan')]),
        'C': fsm([t('0', '1', 'receive', 'P', 'Plan'), t('1', '2', 'send', 'T', 'Code')]),
        'T': fsm([t('0', '1', 'receive', 'C', 'Code'), t('1', '2', 'send', 'R', 'TestedCode')]),
        'R': fsm([t('0', '1', 'receive', 'T', 'TestedCode'), t('1', '2', 'send', 'Q', 'Merged')]),
        'Q': fsm([t('0', '1', 'receive', 'R', 'Merged')]),
    }
    s = engine.new_session({'roles': list(efsms), 'efsms': efsms,
                            'carries': {'C>T>Code': ['Plan'], 'T>R>TestedCode': ['Plan', 'Code'], 'R>Q>Merged': ['Code']}}, id='s')
    assert engine.send(s, 'P', 'C', 'Plan', 'raise ValueError')['admitted']
    assert engine.send(s, 'C', 'T', 'Code', 'def f(): pass')['admitted']
    code = s.log[-1] if s.log[-1]['kind'] == 'send' else [e for e in s.log if e['kind'] == 'send'][-1]
    assert code['own'] == 'def f(): pass'
    assert code['payload'].endswith('[attached by the program, word for word: Plan from P]\nraise ValueError')
    assert engine.send(s, 'T', 'R', 'TestedCode', 'all pass')['admitted']
    assert engine.send(s, 'R', 'Q', 'Merged', 'approved')['admitted']
    merged = [e for e in s.log if e['kind'] == 'send'][-1]
    assert [(a['label'], a['payload']) for a in merged['attached']] == [('Code', 'def f(): pass')]


def test_json_text_payload_stays_json():
    import json
    efsms = {
        'P': fsm([t('0', '1', 'send', 'S', 'PurchaseOrder'), t('1', '2', 'send', 'A', 'PurchaseOrderCopy')]),
        'S': fsm([t('0', '1', 'receive', 'P', 'PurchaseOrder')]),
        'A': fsm([t('0', '1', 'receive', 'P', 'PurchaseOrderCopy')]),
    }
    s = engine.new_session({'roles': list(efsms), 'efsms': efsms, 'carries': {'P>A>PurchaseOrderCopy': ['PurchaseOrder']}}, id='s')
    assert engine.send(s, 'P', 'S', 'PurchaseOrder', 'PO-1: 25 chairs')['admitted']
    own = json.dumps({'total': 12000, 'quantity': 25})
    assert engine.send(s, 'P', 'A', 'PurchaseOrderCopy', own)['admitted']
    copy = [e for e in s.log if e['kind'] == 'send'][-1]
    parsed = json.loads(copy['payload'])
    assert parsed['quantity'] == 25 and parsed['attached_by_program'] == {'PurchaseOrder from P': 'PO-1: 25 chairs'}


def test_decided_values_are_the_roles_own():
    from protoguard_maf import prompts
    efsms = {'Buyer': fsm([t('0', '1', 'send', 'Seller', 'QuoteRequest'), t('1', '2', 'receive', 'Seller', 'Quote')]),
             'Seller': fsm([t('0', '1', 'receive', 'Buyer', 'QuoteRequest'), t('1', '2', 'send', 'Buyer', 'Quote')])}
    s = engine.new_session({'roles': list(efsms), 'efsms': efsms,
                            'facts': {'Quote': {'total': {'type': 'Money', 'source': 'decided'}}}}, id='s')
    text = prompts.system(s, 'Seller', {'goal': 'Answer.', 'material': ''})
    assert 'The values you decide yourself are yours to give and come from no document: Quote.total' in text
    assert 'decide yourself' not in prompts.system(s, 'Buyer', {'goal': 'Buy.', 'material': 'chairs'})


def test_knowledge_from_the_analysis_is_shown():
    from protoguard_maf import prompts
    efsms = {'SupplierA': fsm([t('0', '1', 'send', 'Procurement', 'Quote')]),
             'Procurement': fsm([t('0', '1', 'receive', 'SupplierA', 'Quote')])}
    k = {'SupplierA': {'receives': [], 'sends': [{'to': 'Procurement', 'label': 'Quote', 'content': 'the offer'}],
                       'rules': ['Procurement requests quotes from both suppliers.'], 'decided': []}}
    s = engine.new_session({'roles': list(efsms), 'efsms': efsms, 'knowledge': k}, id='s')
    text = prompts.system(s, 'SupplierA', {'material': ''})
    assert '- Quote to Procurement: the offer' in text
    assert 'THE RULES OF THE PROCESS THAT CONCERN YOU (word for word from the intent):\n- Procurement requests quotes from both suppliers.' in text
    assert 'YOUR PART OF THE PROCESS' not in prompts.system(s, 'Procurement', {'material': ''})
