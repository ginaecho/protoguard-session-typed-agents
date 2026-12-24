'use strict';
// The bounded redo: a role that cannot decide, or cannot send a message yet,
// asks the role that fed it for that message again, at most `redo` rounds (default 2), then stops honestly. One redo
// branch per possible feeder; the runtime opens the one the ledger shows. A feeder that is an outcome is never asked
// again; a routing decision and a decision whose branches repeat a loop keep the plain stop.
delete process.env.STJP_REDO;
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const conservative = require('../lib/conservative');
const { obligations } = require('../lib/obligations');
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

// the Clerk's decision is reached through two paths with two different last senders
const TWO_FEEDERS = () => ({ workflow_name: 'Forms', result: { from: 'Clerk', to: 'Starter' }, rules: [], steps: [
  M('Starter', 'Clerk', 'Case'),
  { decision: { by: 'Starter', branches: [
    { when: 'route A', steps: [M('Starter', 'Alice', 'GoA'), M('Alice', 'Clerk', 'FormA')] },
    { when: 'route B', steps: [M('Starter', 'Bob', 'GoB'), M('Bob', 'Clerk', 'FormB')] }] } },
  { decision: { by: 'Clerk', branches: [
    { when: 'accepts', steps: [M('Clerk', 'Starter', 'Accepted')] },
    { when: 'refuses, with the reason', steps: [M('Clerk', 'Starter', 'Refused')] }] } }] });

// one per redo branch: the notice whose label is the branch's own (a bounded branch also tells the other roles by an
// Info label, so that its budget counts the branch once)
const redoNotices = (c, by) => Object.entries(c.notices).filter(([l, n]) => n.by === by && n.redo && l === n.branch).map(([l, n]) => ({ ...n.redo, notice: l }));

// ------------------------------------------------------------ the compiler

test('a judgement gets `redo` rounds of asking its feeder again, then the plain honest stop', () => {
  const c = compile(EXPENSE());
  assert.ok(c.ok, c.errors);
  const r = redoNotices(c, 'Manager');
  assert.deepStrictEqual(r.map((x) => [x.from, x.label, x.round, x.of]).sort(), [['Employee', 'Expense', 1, 2], ['Employee', 'Expense', 2, 2]]);
  // each round: the program asks the Employee, the Employee restates Expense with the same fields
  assert.strictEqual((c.source.match(/RecheckExpense\(content: String\) from Manager to Employee;/g) || []).length, 2);
  assert.strictEqual((c.source.match(/ExpenseRechecked\(amount: Double, note: String\) from Employee to Manager;/g) || []).length, 2);
  assert.strictEqual(c.restatements.ExpenseRechecked, 'Expense');
  // the third asking has the plain stop: the interim result reaches the final recipient
  assert.match(c.source, /InterimResult\(content: String\) from Finance to Employee;/);
  const plain = Object.values(c.notices).filter((n) => n.by === 'Manager' && n.kind === 'not_decided' && !n.redo);
  // the stop after the rounds, and beside each redo the fallback stop the runtime opens only when no redo fits the
  // ledger or the run's redo budget is spent (one budget per run for every redo: comp K)
  assert.strictEqual(plain.filter((n) => n.spent).length, 1);
  assert.strictEqual(plain.filter((n) => n.fallback).length, 2);
  assert.ok(plain.every((n) => n.stop));
  // every redo branch shares the run's budget of 2
  const redoLabels = r.map((x) => x.notice);
  assert.ok(redoLabels.every((l) => c.bounds[l] === 2), JSON.stringify(c.bounds));
  assert.deepStrictEqual([...c.boundGroups[redoLabels[0]]].sort(), [...redoLabels].sort());
});

test('redo 0 (option, workflow or STJP_REDO) keeps the plain honest stop', () => {
  assert.deepStrictEqual(redoNotices(compile(EXPENSE(), null, { redo: 0 }), 'Manager'), []);
  assert.deepStrictEqual(redoNotices(compile({ ...EXPENSE(), redo: 0 }), 'Manager'), []);
  assert.strictEqual(redoNotices(compile({ ...EXPENSE(), redo: 1 }), 'Manager').length, 1);
  process.env.STJP_REDO = '0';
  try { assert.deepStrictEqual(redoNotices(compile(EXPENSE()), 'Manager'), []); } finally { delete process.env.STJP_REDO; }
});

test('every possible feeder gets its own redo branch, in every round', () => {
  const c = compile(TWO_FEEDERS());
  assert.ok(c.ok, c.errors);
  const r = redoNotices(c, 'Clerk');
  assert.deepStrictEqual(r.map((x) => `${x.from}>${x.label}#${x.round}`).sort(),
    ['Alice>FormA#1', 'Alice>FormA#2', 'Bob>FormB#1', 'Bob>FormB#2']);
  // the Starter decided first, with nothing received: the plain stop
  assert.deepStrictEqual(redoNotices(c, 'Starter'), []);
});

test('a feeder that is an outcome is never asked again (a second payment is not a redo)', () => {
  const wf = EXPENSE();
  wf.steps[0] = M('Employee', 'Manager', 'Payment', { can_fail: false });   // "pay": an effect, so an outcome
  assert.deepStrictEqual(redoNotices(compile(wf), 'Manager'), []);
  // declared not an outcome, with the reason: asked again
  const ok = { ...wf, not_outcomes: [{ label: 'Payment', reason: 'a payment request form, not a payment' }] };
  assert.strictEqual(redoNotices(compile(ok), 'Manager').length, 2);
});

test('a routing decision and a decision whose branch repeats a loop keep the plain stop', () => {
  const routed = { workflow_name: 'R', rules: [], steps: [
    M('A', 'B', 'Amount', { fields: { n: { type: 'Number', source: 'material' } }, can_fail: false }),
    { decision: { by: 'B', branches: [
      { when: 'small', if: 'Amount.n <= 10', steps: [M('B', 'A', 'Small')] },
      { when: 'large', if: 'Amount.n > 10', steps: [M('B', 'A', 'Large')] }] } }] };
  assert.deepStrictEqual(redoNotices(compile(routed), 'B'), []);
  const loop = { workflow_name: 'L', rules: [], steps: [{ loop: { name: 'Review', max: 2, steps: [
    M('Writer', 'Editor', 'Draft'),
    { decision: { by: 'Editor', branches: [
      { when: 'approves', steps: [M('Editor', 'Writer', 'Approved')] },
      { when: 'asks for changes', steps: [M('Editor', 'Writer', 'Changes'), { repeat: 'Review' }] }] } }] } }] };
  const c = compile(loop);
  assert.ok(c.ok, c.errors);
  assert.deepStrictEqual(redoNotices(c, 'Editor'), []);
});

test('nuScr accepts the redo paths', { skip: !haveNuscr }, async () => {
  for (const wf of [EXPENSE(), TWO_FEEDERS()]) {
    const c = compile(wf);
    const r = await nuscr.check(c.source);
    assert.ok(r.ok, `${r.error}\n${c.source}`);
  }
});

// ------------------------------------------------------------ stage 3: within the line

test('the redo paths stay within the outcomes of the intent (conservative.check, outcome mode)', () => {
  for (const wf of [EXPENSE(), TWO_FEEDERS()]) {
    const ob = obligations(wf);
    const base = compile(ob.base, null, { honest: false });
    const ext = compile(wf);
    const outcomes = [...new Set(['Paid', 'ManagerApproval', 'ManagerDecline', 'Accepted', 'Refused'])];
    const v = conservative.check(base, ext, { final: wf.result.to, compensations: ob.compensations, onStop: ob.onStop, outcomes });
    assert.ok(v.ok, JSON.stringify(v.findings));
  }
});

test('a redo that restated an outcome would be refused (the check is not vacuous)', () => {
  const wf = EXPENSE();
  const ob = obligations(wf);
  const base = compile(ob.base, null, { honest: false });
  const ext = compile(wf);
  // pretend the restated message were the outcome itself: Paid sent again inside the redo
  const bad = { ...ext, source: ext.source.replace(/ExpenseRechecked\(amount: Double, note: String\) from Employee to Manager;/,
    'Paid(content: String) from Finance to Employee;\n        ExpenseRechecked(amount: Double, note: String) from Employee to Manager;') };
  const v = conservative.check(base, bad, { final: 'Employee', compensations: ob.compensations, onStop: ob.onStop, outcomes: ['Paid', 'ManagerApproval', 'ManagerDecline'] });
  assert.ok(!v.ok);
});

// ------------------------------------------------------------ the runtime

async function session(wf) {
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  const s = engine.newSession({ id: 'r', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  return { c, s };
}
const peer = (s, role, label) => s.efsms[role].transitions.find((t) => t.dir === 'send' && t.label === label).peer;
const round = (c, by, n, from) => redoNotices(c, by).find((x) => x.round === n && (!from || x.from === from)).notice;

test('runtime: the Manager asks the Employee again, the restated expense settles it, the expense is paid', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE());
  const r1 = round(c, 'Manager', 1);
  const approves = Object.keys(c.notices).find((l) => c.notices[l].by === 'Manager' && c.notices[l].when === 'approves' &&
    s.efsms.Manager.transitions.some((t) => t.label === l));
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960, note: 'hotel' }), act('Manager', 'ExpenseRechecked', { amount: 960, note: 'hotel, receipt attached' })],
    // the second answer: approve, in the copy of the decision the Manager now stands in
    Manager: [act(peer(s, 'Manager', r1), r1, 'the receipt is missing'), () => {
      const open = engine.allowedSends(s, 'Manager').find((a) => c.notices[a.label] && c.notices[a.label].when === 'approves');
      return JSON.stringify([JSON.parse(act(open.to, open.label, 'receipt now attached')), JSON.parse(act('Finance', 'ManagerApproval', 'approved'))]);
    }],
    Finance: [act('Employee', 'Paid', 'paid 960')],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD, hotel' } }, refereeSettings: null });
  assert.ok(approves);
  const sent = s.log.filter((e) => e.kind === 'send' && !c.notices[e.label]).map((e) => e.label);
  assert.deepStrictEqual(sent, ['Expense', 'RecheckExpense', 'ExpenseRechecked', 'ManagerApproval', 'Paid'], JSON.stringify(result));
  assert.strictEqual(result.outcome, 'complete');
});

test('runtime: after `redo` rounds the decision stops honestly', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE());
  const nd = (n) => () => {
    const open = engine.allowedSends(s, 'Manager').find((a) => c.notices[a.label] && c.notices[a.label].kind === 'not_decided');
    return act(open.to, open.label, `still no receipt (${n})`);
  };
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960, note: 'hotel' }), act('Manager', 'ExpenseRechecked', { amount: 960, note: 'hotel' }),
      act('Manager', 'ExpenseRechecked', { amount: 960, note: 'hotel' })],
    Manager: [nd(1), nd(2), nd(3)],
    Finance: [JSON.stringify({ to: 'Employee', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: the Manager could not decide' })],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD, hotel' } }, refereeSettings: null });
  assert.strictEqual(result.outcome, 'unresolved');
  assert.strictEqual(s.log.filter((e) => e.kind === 'send' && e.label === 'RecheckExpense').length, 2);
  assert.ok(!s.log.some((e) => e.kind === 'send' && e.label === 'ManagerApproval'));
});

test('runtime: only the redo branch of the role that actually fed the Clerk is open', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(TWO_FEEDERS());
  const toB = Object.keys(c.notices).find((l) => c.notices[l].by === 'Starter' && c.notices[l].when === 'route B' &&
    s.efsms.Starter.transitions.some((t) => t.label === l));
  const backend = await createBackend({ backend: 'fake', replies: {
    Starter: [act('Clerk', 'Case', 'case 7'), JSON.stringify([JSON.parse(act(peer(s, 'Starter', toB), toB, 'B')), JSON.parse(act('Bob', 'GoB', 'go'))])],
    Bob: [act('Clerk', 'FormB', 'form B'), act('Clerk', 'FormBRechecked', 'form B, signed')],
    Clerk: [() => {
      const open = engine.allowedSends(s, 'Clerk').filter((a) => c.notices[a.label] && c.notices[a.label].redo);
      const closed = runtime.redoClosed(s, 'Clerk', round(c, 'Clerk', 1, 'Alice'));
      assert.match(closed, /asks Alice for FormA, but the message Clerk received last is FormB from Bob/);
      assert.strictEqual(runtime.redoClosed(s, 'Clerk', round(c, 'Clerk', 1, 'Bob')), null);
      const r1 = round(c, 'Clerk', 1, 'Bob');
      assert.ok(open.some((a) => a.label === r1));
      return act(peer(s, 'Clerk', r1), r1, 'unsigned');
    }, () => {
      const open = engine.allowedSends(s, 'Clerk').find((a) => c.notices[a.label] && c.notices[a.label].when === 'accepts');
      return JSON.stringify([JSON.parse(act(open.to, open.label, 'signed now')), JSON.parse(act('Starter', 'Accepted', 'accepted'))]);
    }],
  } });
  const result = await runtime.run({ session: s, backend, briefs: {}, refereeSettings: null });
  assert.strictEqual(result.outcome, 'complete', JSON.stringify(result.error));
  const asked = s.log.filter((e) => e.kind === 'send' && /^Recheck/.test(e.label)).map((e) => `${e.label}>${e.to}`);
  assert.deepStrictEqual(asked, ['RecheckFormB>Bob']);
});

// ------------------------------------------------------------ R7: an outcome the values fix carries a guard

const LEAVE = (when, checks) => ({ workflow_name: 'Leave', rules: [], steps: [
  M('Employee', 'Manager', 'LeaveRequest', { fields: { start: { type: 'Date', source: 'material' } }, can_fail: false }),
  { decision: { by: 'Manager', branches: [
    { when: 'approves the leave', steps: [M('Manager', 'Employee', 'LeaveApproved')] },
    { when, steps: [M('Manager', 'Employee', 'LeaveDeclined', checks ? { checks } : {})] }] } }] });

test('R7: a judgement branch that states a condition on values needs a guard on its outcome, or routing', () => {
  const bad = compile(LEAVE('declines leave inside the blackout period'), null, { valueGuards: true });
  assert.ok(!bad.ok);
  assert.match(bad.errors.join('\n'), /states a condition on values \("inside the blackout period"\), but LeaveDeclined carries no check of it/);
  // guarded: the gate refuses a decline outside the period (Theorem 5), the Manager still judges within it
  const guarded = compile(LEAVE('declines leave inside the blackout period',
    ["LeaveRequest.start >= '2026-12-20' and LeaveRequest.start <= '2027-01-03'"]), null, { valueGuards: true });
  assert.ok(guarded.ok, guarded.errors);
  // a judgement without a stated condition needs nothing
  assert.ok(compile(LEAVE('declines, with the reason'), null, { valueGuards: true }).ok);
  // a plain compile (no requireRules) notes it instead: older corpora keep compiling
  const plain = compile(LEAVE('declines leave inside the blackout period'));
  assert.ok(plain.ok && plain.notes.some((n) => /states a condition on values/.test(n)));
});

test('stjp plan\'s stop checks (strict and outcome mode, C7) accept the redo paths', () => {
  for (const wf of [EXPENSE(), TWO_FEEDERS()]) {
    const c = compile(wf, null, { stopChecks: true });
    assert.ok(c.ok, c.errors && c.errors.join('\n'));
  }
});

test('a declared outcome is never asked for again', () => {
  const wf = { ...EXPENSE(), outcomes: ['Expense', 'ManagerApproval', 'Paid', 'ManagerDecline'] };
  assert.deepStrictEqual(redoNotices(compile(wf), 'Manager'), []);
});

// the outcome set of the redo is the one `stjp plan` checks (declared or cited by a rule, minus not_outcomes); a cited
// request is asked again only when the intent lists it in not_outcomes; the effect guess by name is opt-in
test('a request a rule cites is asked again only when not_outcomes lists it', () => {
  const { compile: compileWf } = require('../lib/compile');
  const wf = { workflow_name: 'Approve', steps: [
    { message: { from: 'Clerk', to: 'Manager', label: 'ApprovalRequest', content: 'the request' } },
    { decision: { by: 'Manager', branches: [
      { when: 'approve', steps: [{ message: { from: 'Manager', to: 'Clerk', label: 'Approval', content: 'approved' } }] },
      { when: 'reject', steps: [{ message: { from: 'Manager', to: 'Clerk', label: 'Rejection', content: 'rejected' } }] }] } },
  ], rules: [{ rule: 'a request is approved or rejected', enforced_by: ['ApprovalRequest', 'Approval', 'Rejection'] }] };
  const asks = (c) => Object.values(c.relays ? c.notices : {}).some((n) => n.redo && n.redo.label === 'ApprovalRequest');
  const plain = compileWf(wf);
  assert.ok(plain.ok, JSON.stringify(plain.errors));
  assert.strictEqual(asks(plain), false);
  assert.ok(plain.notes.some((n) => /not asked again, as outcomes a rule cites: .*ApprovalRequest/.test(n)), plain.notes.join('\n'));
  const listed = compileWf({ ...wf, not_outcomes: [{ label: 'ApprovalRequest', reason: 'a request: sending it again changes no outcome' }] });
  assert.ok(listed.ok, JSON.stringify(listed.errors));
  assert.strictEqual(asks(listed), true);
  assert.strictEqual(asks(compileWf(wf, null, { redoScope: 'effects' })), true);
});

// stage 3's outcome check: a restated outcome is an outcome of its own, which the intent never produces; so the plan
// refuses the opt-in effect guess when it would ask for a cited outcome again, and accepts the default
test('stjp plan refuses a redo that restates an outcome, and accepts the default', () => {
  const { compile: compileWf } = require('../lib/compile');
  const wf = { workflow_name: 'Approve', steps: [
    { message: { from: 'Clerk', to: 'Manager', label: 'ApprovalRequest', content: 'the request' } },
    { decision: { by: 'Manager', branches: [
      { when: 'approve', steps: [{ message: { from: 'Manager', to: 'Clerk', label: 'Approval', content: 'approved' } }] },
      { when: 'reject', steps: [{ message: { from: 'Manager', to: 'Clerk', label: 'Rejection', content: 'rejected' } }] }] } },
  ], rules: [{ rule: 'a request is approved or rejected', enforced_by: ['ApprovalRequest', 'Approval', 'Rejection'] }] };
  const guessed = compileWf(wf, null, { stopChecks: true, redoScope: 'effects' });
  assert.ok(!guessed.ok);
  assert.match(guessed.errors.join('\n'), /ApprovalRequestRechecked is an outcome the intent's protocol never produces/);
  assert.ok(compileWf(wf, null, { stopChecks: true }).ok);
  assert.ok(compileWf({ ...wf, not_outcomes: [{ label: 'ApprovalRequest', reason: 'a request' }] }, null, { stopChecks: true }).ok);
});

// the rounds are one budget per path (comp k of the design): a role inside another
// role's redo copy keeps the rounds left, so it is no dead end there; where the path's rounds are used up its plain
// stop is marked spent
test('a role inside another role\'s redo copy keeps the rounds that are left', { skip: !require('fs').existsSync(require('../lib/nuscr').livePath()) }, async () => {
  const { compile: compileWf } = require('../lib/compile');
  const nuscrLib = require('../lib/nuscr');
  const availability = require('../lib/availability');
  const wf = { workflow_name: 'Refund', redo: 2, steps: [
    { message: { from: 'Customer', to: 'Support', label: 'Request', content: 'the request' } },
    { decision: { by: 'Support', branches: [
      { when: 'eligible', steps: [
        { message: { from: 'Support', to: 'Finance', label: 'Ask', content: 'the approval request' } },
        { decision: { by: 'Finance', branches: [
          { when: 'approve', steps: [{ message: { from: 'Finance', to: 'Customer', label: 'Granted', content: 'granted' } }] },
          { when: 'reject', steps: [{ message: { from: 'Finance', to: 'Customer', label: 'Refused', content: 'refused' } }] }] } }] },
      { when: 'not eligible', steps: [{ message: { from: 'Support', to: 'Customer', label: 'Refusal', content: 'refused' } }] }] } },
  ] };
  const c = compileWf(wf);
  assert.ok(c.ok, JSON.stringify(c.errors));
  assert.ok(Object.values(c.notices).some((n) => n.by === 'Finance' && n.spent), 'the used-up rounds are marked');
  const v = await nuscrLib.check(c.source);
  assert.ok(v.ok, v.error);
  const a = availability.check({ efsms: v.efsms, notices: c.notices, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements },
    { workflow: wf, outcomes: ['Granted', 'Refused', 'Refusal'] });
  assert.deepStrictEqual(a.violations.filter((x) => x.kind === 'A2'), []);
});

// the loop encoding (redoEncoding 'loop'): the redo branch repeats the decision in a bounded loop instead of copying it
// with everything after it; all redo loops share one budget (the path's rounds); when it is used up the runtime closes
// the redo branches and the plain stop beside them opens. It is the first level of the size fallback
test('the redo as loops: one budget for every redo loop, the same run, a smaller protocol', { skip: !require('fs').existsSync(require('../lib/nuscr').livePath()) }, async () => {
  const { compile: compileWf } = require('../lib/compile');
  const nuscrLib = require('../lib/nuscr');
  const availability = require('../lib/availability');
  const conservative = require('../lib/conservative');
  const engineLib = require('../lib/engine');
  const runtimeLib = require('../lib/runtime');
  const { createBackend: backendOf } = require('../lib/roles');
  const M2 = (from, to, label) => ({ message: { from, to, label, content: label } });
  const wf = { workflow_name: 'Refund', redo: 2, steps: [M2('Customer', 'Support', 'Request'),
    { decision: { by: 'Support', branches: [
      { when: 'eligible', steps: [M2('Support', 'Finance', 'Ask'), { decision: { by: 'Finance', branches: [
        { when: 'approve', steps: [M2('Finance', 'Customer', 'Granted')] }, { when: 'reject', steps: [M2('Finance', 'Customer', 'Refused')] }] } }] },
      { when: 'not eligible', steps: [M2('Support', 'Customer', 'Refusal')] }] } }] };
  const copy = compileWf(wf);
  const loop = compileWf(wf, null, { redoEncoding: 'loop' });
  assert.ok(copy.ok && loop.ok);
  assert.ok(loop.lines < copy.lines, `${loop.lines} lines against ${copy.lines}`);
  assert.match(loop.source, /rec RedoLoopSupport \{/);
  // one shared budget of 2 over the redo branches of both loops
  const redoTags = Object.keys(loop.bounds);
  assert.ok(redoTags.length >= 2 && redoTags.every((l) => loop.bounds[l] === 2 && loop.boundGroups[l].length === redoTags.length));
  const v = await nuscrLib.check(loop.source);
  assert.ok(v.ok, v.error);
  const a = availability.check({ efsms: v.efsms, notices: loop.notices, relays: loop.relays, stopMarks: loop.stopMarks, restatements: loop.restatements },
    { workflow: wf, outcomes: ['Granted', 'Refused', 'Refusal'] });
  assert.deepStrictEqual(a.violations.filter((x) => x.kind !== 'A1'), []);
  const base = compileWf(wf, null, { honest: false });
  assert.ok(conservative.check(base, loop, { outcomes: ['Granted', 'Refused', 'Refusal'] }).ok);
  // the run: two redo requests, then the budget is used up and the plain stop is the honest move
  const s = engineLib.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard', analysis: { protocol: v.protocol, roles: v.roles,
    projections: v.projections, efsms: v.efsms, bounds: loop.bounds, boundGroups: loop.boundGroups, notices: loop.notices,
    descriptions: loop.descriptions, relays: loop.relays, stopMarks: loop.stopMarks, restatements: loop.restatements } });
  s.escape = true;
  const backend = await backendOf({ backend: 'fake', replies: {
    Customer: ['{"label": "Request", "payload": "a refund"}', '{"label": "RequestRechecked", "payload": "again"}', '{"label": "RequestRechecked", "payload": "again"}'],
    Support: ['{"blocked": "the order record is missing"}', '{"blocked": "still missing"}', '{"blocked": "still missing"}'] } });
  const out = await runtimeLib.run({ session: s, briefs: {}, backend });
  assert.strictEqual(out.outcome, 'unresolved');
  const sent = s.log.filter((e) => e.kind === 'send').map((e) => e.label);
  assert.strictEqual(sent.filter((l) => l === 'RecheckRequest').length, 2);
  assert.strictEqual(sent[sent.length - 1], 'InterimResult');
});

// a redo loop inside a loop of the workflow: nuScr cannot continue the outer loop from inside the inner one, so one is
// unrolled; it must be the redo loop, never the workflow's own loop (its @max budget, conservative.js C5); when that is
// not possible the loop encoding gives way to the next level of the size fallback
test('the redo as loops never unrolls a loop of the workflow', { skip: !require('fs').existsSync(require('../lib/nuscr').livePath()) }, async () => {
  const { compile: compileWf } = require('../lib/compile');
  const conservative = require('../lib/conservative');
  const nuscrLib = require('../lib/nuscr');
  const wf = { workflow_name: 'Rework', redo: 2, steps: [
    { message: { from: 'Client', to: 'Builder', label: 'Spec', content: 'the spec' } },
    { loop: { name: 'Round', max: 2, steps: [
      { message: { from: 'Builder', to: 'Checker', label: 'Build', content: 'the build', can_fail: true } },
      { decision: { by: 'Checker', branches: [
        { when: 'needs another round', steps: [{ message: { from: 'Checker', to: 'Builder', label: 'Rework', content: 'what to fix' } }, { repeat: 'Round' }] },
        { when: 'accepted', steps: [{ message: { from: 'Checker', to: 'Client', label: 'Accepted', content: 'accepted' } }] }] } }] } },
  ] };
  const base = compileWf(wf, null, { honest: false });
  const c = compileWf(wf, null, { redoEncoding: 'loop', unroll: base.unrolledBy || 'auto' });
  assert.ok(c.ok, JSON.stringify(c.errors));
  if (c.unrolledBy) assert.strictEqual(c.unrolledBy, 'inner');
  assert.match(c.source, /rec Round \{/);
  const v = await nuscrLib.check(c.source);
  assert.ok(v.ok, v.error);
  const r = conservative.check(base, c, { outcomes: ['Accepted'] });
  assert.ok(r.ok, JSON.stringify(r.findings.slice(0, 2)));
});
