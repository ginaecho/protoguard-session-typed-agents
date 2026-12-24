'use strict';
// The scheduler's limits: a role that gives no admissible answer after its retries, or no
// answer in time, is not left in a dead end. The program takes the protocol's honest move for it and the ledger
// records where (step, role, state, cause). A redo cannot loop: its rounds are in the protocol.
delete process.env.STJP_REDO;
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: label, ...extra } });
const act = (to, label, payload) => JSON.stringify({ to, label, payload });
const EXPENSE = () => ({ workflow_name: 'Expense', result: { from: 'Finance', to: 'Employee' }, rules: [], steps: [
  M('Employee', 'Manager', 'Expense', { fields: { amount: { type: 'Money', source: 'material' } }, can_fail: false }),
  { decision: { by: 'Manager', branches: [
    { when: 'approves', steps: [M('Manager', 'Finance', 'ManagerApproval'), M('Finance', 'Employee', 'Paid')] },
    { when: 'declines, with the reason', steps: [M('Manager', 'Employee', 'ManagerDecline')] }] } }] });

async function session(wf, options = {}) {
  const c = compile(wf, null, options);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  return { c, s };
}

test('a role that never gives an admissible answer: the scheduler takes its honest move, the stop reaches the Employee', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE(), { redo: 0 });
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960, note: 'hotel' })],
    Manager: Array(8).fill(act('Finance', 'Paid', 'not mine to send')),
    Finance: [JSON.stringify({ to: 'Employee', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: the Manager could not answer' })],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD' } }, refereeSettings: null });
  assert.strictEqual(result.outcome, 'unresolved', JSON.stringify(result));
  const t = s.log.find((e) => e.kind === 'timeout');
  assert.ok(t, 'the ledger records the ended turn');
  assert.strictEqual(t.role, 'Manager');
  assert.strictEqual(t.handled, 'honest');
  assert.match(t.cause, /no admissible message after 4 tries/);
  assert.ok(Number.isInteger(t.step) && t.state !== undefined);
  assert.ok(s.log.some((e) => e.kind === 'send' && c.stopMarks[e.label] && e.to === 'Employee'), 'the interim result reaches the final recipient');
});

test('a role that does not answer in time: the scheduler ends its turn honestly and records the step', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE(), { redo: 0 });
  const fake = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960, note: 'hotel' })],
    Finance: [JSON.stringify({ to: 'Employee', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: no answer from the Manager' })],
  } });
  // the Manager's model never answers
  const backend = { open: async (role, sys) => (role === 'Manager'
    ? { ask: () => new Promise(() => {}), close: async () => {} } : fake.open(role, sys)) };
  const result = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD' } }, refereeSettings: null, turnTimeout: 200 });
  assert.strictEqual(result.outcome, 'unresolved', JSON.stringify(result));
  const t = s.log.find((e) => e.kind === 'timeout');
  assert.ok(t && t.role === 'Manager' && t.handled === 'honest' && /no answer within/.test(t.cause), JSON.stringify(t));
});

test('a redo cannot loop: a Manager that keeps sending the input back stops after the bound, the scheduler is not needed', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE(), { redo: 2 });
  const back = () => {
    const open = engine.allowedSends(s, 'Manager').find((a) => c.notices[a.label] && c.notices[a.label].kind);
    return act(open.to, open.label, 'the amount is not itemised');
  };
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960, note: 'hotel' }), ...Array(5).fill(act('Manager', 'ExpenseRechecked', { amount: 960, note: 'hotel' }))],
    Manager: Array(6).fill(0).map(() => back),
    Finance: [JSON.stringify({ to: 'Employee', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED' })],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD' } }, refereeSettings: null });
  assert.strictEqual(result.outcome, 'unresolved');
  assert.strictEqual(s.log.filter((e) => e.kind === 'send' && /^Recheck/.test(e.label)).length, 2);
  assert.ok(!s.log.some((e) => e.kind === 'timeout'));
});
