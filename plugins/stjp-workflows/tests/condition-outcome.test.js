'use strict';
// A label a rule cites (its enforced_by, or its condition: "the Verifier approves after the Findings") counts as an outcome by
// default, so its decider is never asked again for it and stops at once (the long-case benchmark: a Tax Verifier's
// "not yet" ended the run without one re-check). The workflow must say what the label is.
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');

const workflow = (extra = {}) => ({
  workflow_name: 'review', ...extra,
  rules: [{ rule: 'The Verifier decides on the findings.', enforced_by: ['Approval', 'Rejection'], after: 'Findings' }],
  steps: [
    { message: { from: 'Requester', to: 'Auditor', label: 'Request', content: 'what to audit' } },
    { message: { from: 'Auditor', to: 'Verifier', label: 'Findings', content: 'the audit findings' } },
    { decision: { by: 'Verifier', branches: [
      { when: 'approves', steps: [{ message: { from: 'Verifier', to: 'Requester', label: 'Approval', content: 'approved' } }] },
      { when: 'rejects', steps: [{ message: { from: 'Verifier', to: 'Requester', label: 'Rejection', content: 'why' } }] }] } },
  ],
});
const redoTo = (c, from) => Object.values(c.notices || {}).some((n) => n && n.redo && n.redo.from === from);

test('a condition-only outcome that costs a redo is reported, with the decider and the sender', () => {
  const c = compile(workflow(), null, { requireRules: true });
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.deepStrictEqual(c.redoLost, [{ role: 'Verifier', from: 'Auditor', label: 'Findings' }]);
  assert.ok(!redoTo(c, 'Auditor'));
});

test('"not_outcomes" lets the decider ask again; "outcomes" keeps the stop; either way nothing is reported', () => {
  const asked = compile(workflow({ not_outcomes: [{ label: 'Findings', reason: 'findings are information; asking again acts on nothing' }] }), null, { requireRules: true });
  assert.ok(asked.ok, (asked.errors || []).join('\n'));
  assert.deepStrictEqual(asked.redoLost, []);
  assert.ok(redoTo(asked, 'Auditor'), 'the Verifier may ask the Auditor again');
  const kept = compile(workflow({ outcomes: ['Approval', 'Rejection', 'Findings'] }), null, { requireRules: true });
  assert.ok(kept.ok, (kept.errors || []).join('\n'));
  assert.deepStrictEqual(kept.redoLost, []);
  assert.ok(!redoTo(kept, 'Auditor'));
});

test('a label a rule enforces is asked about too (the long-case benchmark: "must have both quotes before it awards")', () => {
  const enforced = workflow();
  enforced.rules.push({ rule: 'The Auditor must send findings.', enforced_by: ['Findings'] });
  assert.deepStrictEqual(compile(enforced, null, { requireRules: true }).redoLost, [{ role: 'Verifier', from: 'Auditor', label: 'Findings' }]);
});

test('a label whose name is an effect, or that is declared, is an outcome without a question', () => {
  const paid = workflow();
  paid.steps[1].message.label = 'Payment';
  paid.rules = [{ rule: 'The Verifier decides on the payment.', enforced_by: ['Approval', 'Rejection'], after: 'Payment' }];
  assert.deepStrictEqual(compile(paid, null, { requireRules: true }).redoLost, []);
});
