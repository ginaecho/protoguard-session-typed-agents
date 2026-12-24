'use strict';
// The same label sent in several places with different "checks" is split by the compiler into one label
// per checks set (PaymentInstruction, PaymentInstruction2), with the references following; a label whose
// value is read elsewhere is left as written and still refused.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const nuscr = require('../lib/nuscr');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: label, ...extra } });
const MONEY = { amount: 'Money' };

const wf = ({ first = 'PaymentInstruction.amount == IntakeApproval.amount', second = 'PaymentInstruction.amount == SeniorApproval.amount',
  branchIf, rules = [], outcomes } = {}) => ({
  workflow_name: 'Payment approval',
  steps: [
    M('Customer', 'Intake', 'Request', { fields: { amount: 'Money' } }),
    { decision: { by: 'Intake', branches: [
      { when: 'the amount is small', steps: [
        M('Intake', 'Cashier', 'IntakeApproval', { fields: MONEY }),
        M('Intake', 'Cashier', 'PaymentInstruction', { fields: MONEY, checks: [first] })] },
      { when: 'the amount is large', ...(branchIf ? { if: branchIf } : {}), steps: [
        M('Intake', 'Senior', 'SeniorApproval', { fields: MONEY }),
        M('Senior', 'Cashier', 'PaymentInstruction', { fields: MONEY, checks: [second] })] }] } },
  ],
  ...(outcomes ? { outcomes } : {}),
  rules,
});

const labelsOf = (c) => c.workflow.steps.flatMap(function f(s) {
  return s.message ? [s.message.label] : s.decision ? s.decision.branches.flatMap((b) => b.steps.flatMap(f)) : [];
});

test('differing checks on a label give each place its own label', () => {
  const c = compile(wf());
  assert.ok(c.ok, JSON.stringify(c.errors));
  assert.ok(labelsOf(c).includes('PaymentInstruction2'));
  assert.ok(c.notes.some((n) => /PaymentInstruction is sent with different checks in 2 places.*PaymentInstruction2/.test(n)), c.notes.join('\n'));
  assert.deepStrictEqual(c.checks.PaymentInstruction, ['PaymentInstruction.amount == IntakeApproval.amount']);
  assert.deepStrictEqual(c.checks.PaymentInstruction2, ['PaymentInstruction2.amount == SeniorApproval.amount']);
});

test('rules and outcomes follow the new labels', () => {
  const c = compile(wf({
    outcomes: ['PaymentInstruction'],
    rules: [{ rule: 'payments are instructed', enforced_by: ['PaymentInstruction'] },
      { rule: 'no payment before approval', enforced_by: ['IntakeApproval', 'SeniorApproval'], before: 'PaymentInstruction' }],
  }));
  assert.ok(c.ok, JSON.stringify(c.errors));
  const rules = c.workflow.rules;
  assert.deepStrictEqual(rules[0].enforced_by, ['PaymentInstruction', 'PaymentInstruction2']);
  const before = rules.filter((r) => r.rule === 'no payment before approval');
  assert.deepStrictEqual(before.map((r) => r.before), ['PaymentInstruction', 'PaymentInstruction2']);
  assert.deepStrictEqual(c.workflow.outcomes, ['PaymentInstruction', 'PaymentInstruction2']);
});

test('copies with identical checks are not renamed', () => {
  const same = 'PaymentInstruction.amount > 0';
  const c = compile(wf({ first: same, second: same }));
  assert.ok(c.ok, JSON.stringify(c.errors));
  assert.ok(!labelsOf(c).includes('PaymentInstruction2'));
  assert.ok(!c.notes.some((n) => /different checks/.test(n)));
});

test('a label read by a branch condition is not split and is still refused', () => {
  const c = compile(wf({ branchIf: 'PaymentInstruction.amount > 100' }));
  assert.strictEqual(c.ok, false);
  assert.ok(c.errors.some((e) => /different "checks"/.test(e)), JSON.stringify(c.errors));
});

test('the split workflow passes nuScr', { skip: !haveNuscr }, async () => {
  const c = compile(wf());
  assert.ok(c.ok, JSON.stringify(c.errors));
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
});
