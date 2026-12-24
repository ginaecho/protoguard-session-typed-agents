'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const facts = require('../lib/facts');
const { compile } = require('../lib/compile');

test('explicit text, boolean and word-list sources remain binding', () => {
  for (const type of ['Text', 'Bool', ['approved', 'denied']]) {
    for (const source of ['material', 'received']) {
      const fields = facts.fieldsOf({ fields: { status: { type, source } } });
      assert.equal(fields.status.source, source);
    }
  }
  const spec = { type: 'Text', source: 'material' };
  assert.match(facts.sourceProblem(spec, 'APPROVED', { material: 'DENIED' }), /not.*material/);
  assert.equal(facts.sourceProblem(spec, 'DENIED', { material: 'Status: DENIED.' }), null);
  assert.match(facts.sourceProblem(spec, 'approved', { material: 'unapproved' }), /not.*material/);
  assert.match(facts.sourceProblem({ type: 'Bool', source: 'material' }, true, { material: '{"status":false}' }), /not.*material/);
  assert.equal(facts.sourceProblem({ type: 'Bool', source: 'received' }, false, { received: '{"status":false}' }), null);
  assert.equal(facts.sourceProblem({ type: ['approved', 'denied'], source: 'received' }, 'denied', { received: 'Status: denied.' }), null);
  assert.equal(facts.fieldsOf({ fields: { status: 'Text' } }).status.source, 'decided');
});

test('a material text field has a validated-workflow honest alternative', () => {
  const c = compile({ rules: [], steps: [{ message: { from: 'A', to: 'B', label: 'Status',
    fields: { status: { type: 'Text', source: 'material' } } } }] });
  assert.equal(c.ok, true, c.errors);
  assert.equal(c.facts.Status.status.source, 'material');
  assert.ok(Object.values(c.notices).some((notice) => notice.kind === 'not_yet'));
});

test('repair safety uses literal evidence without dropping its source binding', () => {
  const material = 'D-201 service record: repair is safe; replace the battery for a total 180 USD.';
  const spec = { type: ['safe', 'unsafe'], source: 'material' };
  assert.equal(facts.typeProblem(spec.type, 'safe'), null);
  assert.equal(facts.sourceProblem(spec, 'safe', { material }), null);
  assert.match(facts.sourceProblem(spec, 'unsafe', { material }), /not.*material/);
  assert.match(facts.sourceProblem(spec, 'safe', { material: 'repair is unsafe' }), /not.*material/);
  assert.match(facts.sourceProblem({ type: 'Bool', source: 'material' }, true, { material }), /not.*material/);
  assert.equal(facts.evaluate('Diagnosis.safety == "safe" and Diagnosis.cost <= 250',
    { 'Diagnosis.safety': 'safe', 'Diagnosis.cost': 180 }), true);
  assert.equal(facts.evaluate('Diagnosis.safety == "safe" and Diagnosis.cost <= 250',
    { 'Diagnosis.safety': 'unsafe', 'Diagnosis.cost': 180 }), false);
});
