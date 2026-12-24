'use strict';
// A fact a decision rests on is a typed field with a conflict check (facts.untypedMaterialFacts). Found in the long-case
// benchmark: a claim sent without a date field let two conflicting incident dates reach the fraud screening, and the
// claim was denied instead of held open. And a deciding role is told not to approve on a condition no role can meet.
const test = require('node:test');
const assert = require('node:assert');
const facts = require('../lib/facts');
const engine = require('../lib/engine');
const prompts = require('../lib/role-prompts');
const { parseFsm } = require('../lib/nuscr');
const { compile } = require('../lib/compile');

const BRIEFS = { Claimant: { material: 'Claim form: incident on 3 March. Police report: incident on 13 March. Repair estimate 6,800 credits.' },
  Intake: { material: '' } };
const claim = (fields) => ({ steps: [{ message: { from: 'Claimant', to: 'Intake', label: 'Claim', content: 'the claim', ...(fields ? { fields } : {}) } }] });

test('dates and amounts in a role\'s material must reach the process as typed fields with a conflict check', () => {
  const none = facts.untypedMaterialFacts(claim(), BRIEFS);
  assert.strictEqual(none.length, 2);
  assert.match(none[0], /^Claimant's material holds dates \(3 March, 13 March\), but no message Claimant sends carries a Date field/);
  assert.match(none[1], /money amounts \(6,800 credits\)/);
  const typed = claim({ loss_date: { type: 'Date', source: 'material', conflict_check: 'the date of the incident' },
    amount: { type: 'Money', source: 'material', conflict_check: 'the claimed amount' } });
  assert.deepStrictEqual(facts.untypedMaterialFacts(typed, BRIEFS), []);
  // a field without the conflict check, or from another source, does not count
  const unchecked = claim({ loss_date: { type: 'Date', source: 'material' }, amount: { type: 'Money', source: 'received', conflict_check: 'x' } });
  assert.strictEqual(facts.untypedMaterialFacts(unchecked, BRIEFS).length, 2);
});

test('there is no exception; a role that sends nothing, or holds no such value, is not asked', () => {
  const wf = { ...claim({ amount: { type: 'Money', source: 'material', conflict_check: 'the claimed amount' } }),
    not_facts: [{ role: 'Claimant', type: 'Date', reason: 'no decision in the intent rests on a date' }] };
  assert.strictEqual(facts.untypedMaterialFacts(wf, BRIEFS).length, 1, 'the date is still required');
  assert.deepStrictEqual(facts.untypedMaterialFacts(claim(), { Intake: { material: 'due 2026-10-01' } }), []);
  assert.deepStrictEqual(facts.untypedMaterialFacts(claim(), { Claimant: { material: 'a scratched bumper' } }), []);
});

test('every role reads that a decision rests on the facts the process gives, with no condition no role can meet', () => {
  const FSM = { A: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="B!Approval()", ];\n }', B: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="A?Approval()", ];\n }' };
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard', analysis: {
    protocol: 'P', roles: ['A', 'B'], projections: {}, efsms: Object.fromEntries(Object.entries(FSM).map(([r, f]) => [r, parseFsm(f)])) } });
  assert.match(prompts.system(s, 'A', { material: '' }, ''), /WHEN YOU DECIDE[\s\S]*A fact that no role of this process holds is not missing/);
  assert.match(prompts.system(s, 'A', { material: '' }, ''), /no message you received settles it, choose "not decided"/);
  assert.match(prompts.system(s, 'A', { material: '' }, ''), /do not pick one value yourself or dismiss another as an error/);
});

test('static validation refuses provenance-qualified facts, across domains and without briefs', () => {
  // This wording check catches English provenance qualifiers; semantic aliases need the runtime classifier.
  for (const about of ['the incident date stated on claim form CF-552', 'the total given in ledger Q-4',
    'the price written by the supplier', 'the date shown on the delivery slip', 'the amount recorded in the log',
    'the quantity listed in the inventory', 'the total reported by the auditor', 'the amount according to ledger A',
    'the quantity per the receipt']) {
    const c = compile(claim({ value: { type: 'Money', source: 'material', conflict_check: about } }));
    assert.ok(!c.ok, about);
    assert.match(c.errors.join('\n'), /Name the field by the fact, not the document/);
    assert.match(c.errors.join('\n'), /when the documents disagree, that is the conflict the field exists to stop on/);
  }
  assert.ok(compile(claim({ date: { type: 'Date', source: 'material',
    conflict_check: 'the date on which the loss happened' } })).ok);
  assert.ok(compile(claim({ date: { type: 'Date', source: 'decided',
    conflict_check: 'the date recorded by the reviewer' } })).ok);
});

test('same-type copies of one fact are refused; distinct facts of the same type remain valid', () => {
  const field = (about) => ({ type: 'Date', source: 'material', conflict_check: about });
  const c = compile(claim({ first: field('the delivery date'), second: field('THE  delivery date') }));
  assert.ok(!c.ok);
  assert.match(c.errors.join('\n'), /second repeats first/);
  assert.ok(compile(claim({ shipped: field('the shipment date'), due: field('the payment due date') })).ok);
});

test('collection structure does not make a cached design a material misfit; business qualifiers still do', () => {
  for (const name of ['entry_id', 'entry_amount', 'item_price', 'record_number']) {
    assert.deepStrictEqual(facts.materialMisfits(claim({ [name]: { type: 'Money', source: 'material' } }),
      { Claimant: { material: 'R1: 400 EUR. R2: 600 EUR.' } }), [], name);
  }
  const mismatches = facts.materialMisfits(claim({ settlement_amount: { type: 'Money', source: 'material' },
    record_delivery_date: { type: 'Date', source: 'material' } }), { Claimant: { material: 'Order 8: 400 EUR.' } });
  assert.deepStrictEqual(mismatches.map((m) => m.field), ['settlement_amount', 'record_delivery_date']);
});
