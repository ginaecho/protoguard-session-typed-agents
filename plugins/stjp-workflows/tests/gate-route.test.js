'use strict';
// The gate, the scheduler and the labels together: a message the gate cannot admit is not delivered and the same
// role is asked again with the reason; after MAX_RETRIES + 1 tries the scheduler takes the protocol's honest move
// for it (or reports a failure that names the role, the step and the state). The label a role chooses (or the
// program takes for it) says where the process goes next: a "not decided" / "not yet" with a redo goes back to the
// role that fed it, and the run's report lists every such hand-back (run.routes) and where a run stopped
// (run.failure). "honest_moves": "all" gives every action a "not yet" / "not decided" label.
delete process.env.STJP_REDO;
delete process.env.STJP_HONEST_MOVES;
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
const EXPENSE = (extra = {}) => ({ workflow_name: 'Expense', result: { from: 'Finance', to: 'Employee' }, rules: [], ...extra, steps: [
  M('Employee', 'Manager', 'Expense', { fields: { amount: { type: 'Money', source: 'material' } }, can_fail: false }),
  { decision: { by: 'Manager', branches: [
    { when: 'approves', steps: [M('Manager', 'Finance', 'ManagerApproval'), M('Finance', 'Employee', 'Paid')] },
    { when: 'declines, with the reason', steps: [M('Manager', 'Employee', 'ManagerDecline')] }] } }] });

async function session(wf, options) {
  const c = compile(wf, null, options);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  const s = engine.newSession({ id: 'r', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  return { c, s };
}

test('"honest_moves": "all": every message a role sends after receiving something has a "not yet" label', () => {
  const plain = compile(EXPENSE());
  const all = compile(EXPENSE({ honest_moves: 'all' }));
  assert.ok(plain.ok && all.ok, `${plain.errors} ${all.errors}`);
  const labelsOf = (c) => Object.keys(c.notices).filter((l) => c.notices[l].kind === 'not_yet').join(' ');
  assert.ok(!/ManagerApproval/.test(labelsOf(plain)), labelsOf(plain));
  assert.ok(/ManagerApproval/.test(labelsOf(all)) && /Paid/.test(labelsOf(all)), labelsOf(all));
  // the option and the environment variable give the same protocol; an explicit option wins
  assert.strictEqual(compile(EXPENSE(), null, { honestMoves: 'all' }).source, all.source);
  assert.strictEqual(compile(EXPENSE({ honest_moves: 'all' }), null, { autoNotYet: false, restateNotYet: false }).source, plain.source);
});

test('gate -> same role 4 times -> no honest move: the run fails and says which role, step and state, with the last reason', { skip: !haveNuscr }, async () => {
  const { s } = await session(EXPENSE());
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Paid', 'x'), act('Manager', 'Paid', 'x'), act('Manager', 'Paid', 'x'), act('Manager', 'Paid', 'x')] } });
  const r = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD' } }, refereeSettings: null });
  assert.strictEqual(r.outcome, 'role_failed');
  assert.strictEqual(r.failure.role, 'Employee');
  assert.strictEqual(r.failure.step, 0);
  assert.strictEqual(r.failure.tries, runtime.MAX_RETRIES + 1);
  assert.ok(r.failure.state !== undefined);
  assert.ok(r.failure.lastRejection && r.failure.lastRejection.label === 'Paid', JSON.stringify(r.failure));
  assert.strictEqual(r.rejections, runtime.MAX_RETRIES + 1);
  assert.strictEqual(s.turns.filter((t) => t.role === 'Employee').length, runtime.MAX_RETRIES + 1);   // the same role, each time
});

test('gate -> same role 4 times -> the scheduler takes its "not decided", which goes back to the Employee; the restated expense is paid', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE());
  const wrong = act('Finance', 'Paid', 'paid');                  // not the Manager's to send: the gate refuses it
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960, note: 'hotel' }), act('Manager', 'ExpenseRechecked', { amount: 960, note: 'hotel, receipt attached' })],
    Manager: [wrong, wrong, wrong, wrong, () => {
      const open = engine.allowedSends(s, 'Manager').find((a) => c.notices[a.label] && c.notices[a.label].when === 'approves');
      return JSON.stringify([JSON.parse(act(open.to, open.label, 'receipt attached')), JSON.parse(act('Finance', 'ManagerApproval', 'approved'))]);
    }],
    Finance: [act('Employee', 'Paid', 'paid 960')] } });
  const r = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD, hotel' } }, refereeSettings: null });
  assert.strictEqual(r.outcome, 'complete', JSON.stringify(r));
  assert.strictEqual(r.failure, null);
  assert.strictEqual(r.rejections, runtime.MAX_RETRIES + 1);
  assert.deepStrictEqual(r.routes.map(({ from, to, label }) => ({ from, to, label })), [{ from: 'Manager', to: 'Employee', label: 'Expense' }]);
  assert.ok(/scheduler ended Manager's turn/.test(r.routes[0].cause), r.routes[0].cause);
  const sent = s.log.filter((e) => e.kind === 'send' && !c.notices[e.label]).map((e) => e.label);
  assert.deepStrictEqual(sent, ['Expense', 'RecheckExpense', 'ExpenseRechecked', 'ManagerApproval', 'Paid']);
});

test('the role chooses "not decided" itself: the run goes back to its feeder; after the redo rounds it stops, and run.failure says where', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE());
  const nd = (n) => () => {
    const open = engine.allowedSends(s, 'Manager').find((a) => c.notices[a.label] && c.notices[a.label].kind === 'not_decided');
    return act(open.to, open.label, `no receipt (${n})`);
  };
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960, note: 'hotel' }), act('Manager', 'ExpenseRechecked', { amount: 960, note: 'hotel' }),
      act('Manager', 'ExpenseRechecked', { amount: 960, note: 'hotel' })],
    Manager: [nd(1), nd(2), nd(3)],
    Finance: [JSON.stringify({ to: 'Employee', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: the Manager could not decide' })] } });
  const r = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD, hotel' } }, refereeSettings: null });
  assert.strictEqual(r.outcome, 'unresolved');
  assert.strictEqual(r.routes.length, 2);
  assert.ok(r.routes.every((x) => x.from === 'Manager' && x.to === 'Employee' && x.label === 'Expense'));
  assert.strictEqual(r.failure.role, 'Manager');
  assert.ok(Number.isInteger(r.failure.step), JSON.stringify(r.failure));
  assert.ok(/no receipt \(3\)/.test(r.failure.cause), JSON.stringify(r.failure));
});
