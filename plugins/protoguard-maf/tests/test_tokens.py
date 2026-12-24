"""Tokens that need not be spent: an amount written as an object is a number, an empty
material is said to be empty."""
from protoguard_maf import facts, prompts


def test_amount_object_is_its_amount():
    assert facts.parse_number({'amount': 2400, 'currency': 'USD'}) == 2400
    assert facts.parse_number({'value': '1,040 USD'}) == 1040
    assert facts.parse_number({'amount': 1, 'total': 2}) is None
    assert facts.type_problem('Money', {'amount': 180, 'currency': 'EUR'}) is None


def test_empty_material_is_named_as_none():
    assert 'YOUR MATERIAL: none' in prompts.brief_text({'goal': 'answer', 'material': ''})
    assert 'none' not in prompts.brief_text({'goal': 'answer', 'material': 'order 4471'})


def test_a_received_text_is_not_wrapped():
    # the newsroom Editor read "Street))" as a typo in the draft: "Label(<text>)" put the wrapper's bracket
    # against the text's own; the message is shown as "<label>: <text>"
    from pathlib import Path
    from protoguard_maf import load_workflow, new_session
    s = new_session(load_workflow(Path(__file__).parent / 'fixtures' / 'refund-approval--256cdd80').analysis, id='t')
    text = 'order 4471 (kettle, lid cracked)'
    turn = prompts.turn(s, 'SupportAgent', [{'from': 'Customer', 'to': 'SupportAgent', 'label': 'RefundRequest', 'payload': text}], None, {})
    assert f'- from Customer, RefundRequest: {text}\n' in turn
    assert 'cracked))' not in turn
