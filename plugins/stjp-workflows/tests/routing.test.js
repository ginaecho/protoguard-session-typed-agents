'use strict';
process.env.STJP_REDO = '0';   // these tests script the plain honest stop; the bounded redo (on by default) is tested in redo.test.js
// Routing and judgement: a decision whose branches all have "if" is
// taken by the program on values; a decision without "if" is the role's judgement, never taken for it.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const routing = require('../lib/routing');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: label, ...extra } });
const act = (to, label, payload) => JSON.stringify({ to, label, payload });
const money = (extra = {}) => ({ type: 'Money', source: 'material', ...extra });

// near_limit_expense, written the way the intent means it: the amount routes, the Manager or the Director judges
const EXPENSE = (amountSpec = money()) => ({ workflow_name: 'Expense', result: { from: 'Finance', to: 'Employee' }, rules: [], steps: [
  M('Employee', 'Manager', 'Expense', { fields: { amount: amountSpec }, can_fail: false }),
  { decision: { by: 'Manager', branches: [
    { when: 'the amount is 1000 USD or less', if: 'Expense.amount <= 1000', steps: [
      { decision: { by: 'Manager', branches: [
        { when: 'approves', steps: [M('Manager', 'Finance', 'ManagerApproval'), M('Finance', 'Employee', 'Paid')] },
        { when: 'declines, with the reason', steps: [M('Manager', 'Employee', 'ManagerDecline')] }] } }] },
    { when: 'the amount is above 1000 USD', if: 'Expense.amount > 1000', steps: [
      M('Manager', 'Director', 'ApprovalRequest'),
      { decision: { by: 'Director', branches: [
        { when: 'approves', steps: [M('Director', 'Finance', 'DirectorApproval'), M('Finance', 'Employee', 'Paid')] },
        { when: 'declines, with the reason', steps: [M('Director', 'Employee', 'DirectorDecline')] }] } }] }] } },
] });

const BOUNDED_NEWSROOM = () => ({ workflow_name: 'Newsroom', rules: [], steps: [
    M('Writer', 'Editor', 'Draft'),
    { loop: { name: 'Review', max: 2, steps: [{ decision: { by: 'Editor', branches: [
      { when: 'changes are needed and fewer than two revisions were made',
        steps: [M('Editor', 'Writer', 'ChangeRequest'), M('Writer', 'Editor', 'RevisedDraft'), { repeat: 'Review' }] },
      { when: 'the Editor approves', steps: [M('Editor', 'Writer', 'Approved')] },
    ] } }] } },
  ] });

test('R7: the newsroom revision condition is already enforced by its sole bounded repeat branch', () => {
  const workflow = BOUNDED_NEWSROOM();
  const compiled = compile(workflow, null, { requireRules: true });
  assert.ok(compiled.ok, compiled.errors);
  assert.ok(Object.values(compiled.bounds).includes(2));
  for (const max of [undefined, 3]) {
    const changed = JSON.parse(JSON.stringify(workflow));
    changed.steps[1].loop.max = max;
    const refused = compile(changed, null, { requireRules: true });
    assert.ok(!refused.ok);
    assert.match(refused.errors.join('\n'), /fewer than.*carries no check/);
  }
  const extra = BOUNDED_NEWSROOM();
  extra.steps[1].loop.steps[0].decision.branches.push({
    when: 'another revision path', steps: [M('Editor', 'Writer', 'OtherChange'), { repeat: 'Review' }],
  });
  assert.match(compile(extra, null, { requireRules: true }).errors.join('\n'), /carries no check/);
  const multiple = BOUNDED_NEWSROOM();
  multiple.steps[1].loop.steps[0].decision.branches[0].steps.splice(2, 0,
    M('Editor', 'Writer', 'SecondChange'), M('Writer', 'Editor', 'SecondRevision'));
  assert.match(compile(multiple, null, { requireRules: true }).errors.join('\n'), /carries no check/);
});

test('R7: the gate still refuses a third newsroom revision after accepting its bounded condition',
  { skip: !haveNuscr }, async () => {
    const c = compile(BOUNDED_NEWSROOM(), null, { requireRules: true });
    assert.ok(c.ok, c.errors);
    const r = await nuscr.check(c.source);
    assert.ok(r.ok, r.error);
    const s = engine.newSession({ id: 'newsroom-bound', workflow: { id: 'w', task: 'newsroom' },
      enforcement: 'hard', analysis: { ...r, bounds: c.bounds, notices: c.notices } });
    const label = Object.keys(c.bounds).find((key) => c.bounds[key] === 2);
    assert.ok(engine.send(s, 'Writer', 'Editor', 'Draft', 'draft').admitted);
    for (let round = 0; round < 2; round++) {
      assert.ok(engine.send(s, 'Editor', 'Writer', label, 'changes needed').admitted);
      assert.ok(engine.send(s, 'Editor', 'Writer', 'ChangeRequest', 'revise').admitted);
      assert.ok(engine.send(s, 'Writer', 'Editor', 'RevisedDraft', 'revised').admitted);
    }
    assert.strictEqual(engine.send(s, 'Editor', 'Writer', label, 'third revision').admitted, false);
    assert.strictEqual(s.log.filter((e) => e.kind === 'send' && e.label === 'ChangeRequest').length, 2);
});

// ------------------------------------------------------------ the compiler

test('R1: a decision that mixes "if" branches and branches without "if" is refused, with how to split it', () => {
  const wf = EXPENSE();
  wf.steps[1].decision.branches.push({ when: 'something else', steps: [M('Manager', 'Employee', 'Other')] });
  const c = compile(wf);
  assert.ok(!c.ok);
  assert.match(c.errors.join('\n'), /mixes conditions and judgement: .* have "if", "something else" has none\. .*Split it in two/);
});

test('R3: overlapping or incomplete conditions are refused with a witness', () => {
  const over = EXPENSE(); over.steps[1].decision.branches[1].if = 'Expense.amount >= 1000';
  assert.match(compile(over).errors.join('\n'), /both hold when Expense.amount = 1000\b/);
  const gap = EXPENSE(); gap.steps[1].decision.branches[1].if = 'Expense.amount > 1001';
  assert.match(compile(gap).errors.join('\n'), /no branch holds when Expense.amount = 1000\.5/);
  const product = EXPENSE(); product.steps[1].decision.branches[1].if = 'Expense.amount * Expense.amount > 1000000';
  assert.match(compile(product).errors.join('\n'), /cannot be checked \(two fields are multiplied\)/);
});

test('R4: a routing branch whose words name a role or an act of judgement is refused', () => {
  const wf = EXPENSE(); wf.steps[1].decision.branches[0].when = 'the amount is 1000 USD or less and the Manager approves';
  const errors = compile(wf).errors.join('\n');
  assert.match(errors, /its words name the role Manager and "approves"/);
  assert.match(errors, /route on the values first, then add a decision by that role without "if"/);
  assert.deepStrictEqual(routing.judgementWords('the claim is clear and the settlement at or below the limit', ['Intake']), []);
  assert.deepStrictEqual(routing.judgementWords('needs the senior approver', ['SeniorApprover']), ['the role SeniorApprover']);
});

test('the two-level decision compiles; routing keeps no "not decided" unless the program may need it', async () => {
  const c = compile(EXPENSE());
  assert.ok(c.ok, (c.errors || []).join('\n'));
  const routed = Object.entries(c.notices).filter(([, n]) => n.route);
  assert.deepStrictEqual(routed.filter(([, n]) => n.kind === 'not_decided'), [], 'no value can be missing: no stop path');
  assert.ok(routed.length >= 2);
  // each judgement keeps the role's own "not decided"
  const judged = Object.values(c.notices).filter((n) => n.kind === 'not_decided' && !n.route).map((n) => n.by).sort();
  assert.deepStrictEqual(judged, ['Director', 'Manager']);
  // an amount that may be missing: the program's stop path is kept
  const m = compile(EXPENSE(money({ may_be_missing: true })));
  assert.ok(m.ok, (m.errors || []).join('\n'));
  assert.ok(Object.values(m.notices).some((n) => n.route && n.kind === 'not_decided'));
  if (haveNuscr) assert.ok((await nuscr.check(c.source)).ok);
});

// ------------------------------------------------------------ the runtime

async function session(wf) {
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  const s = engine.newSession({ id: 'r', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  s.escape = true;
  return { c, s };
}
const optionOf = (c, by, when) => Object.keys(c.notices).find((l) => c.notices[l].by === by && c.notices[l].when === when && !l.endsWith('Info'));
const peer = (s, role, label) => s.efsms[role].transitions.find((t) => t.dir === 'send' && t.label === label).peer;

test('the program routes on the amount; the Manager is asked only for its own judgement', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE());
  const approves = optionOf(c, 'Manager', 'approves');
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960 })],
    Manager: [JSON.stringify([JSON.parse(act(peer(s, 'Manager', approves), approves, 'within policy')), JSON.parse(act('Finance', 'ManagerApproval', 'approved'))])],
    Finance: [act('Employee', 'Paid', 'paid 960')],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD' } }, refereeSettings: null });
  assert.strictEqual(result.outcome, 'complete');
  const routed = s.log.find((e) => e.kind === 'condition' && e.auto && e.result === true);
  assert.match(routed.reason, /Expense.amount <= 1000 \(Expense.amount = 960\): true/);
  assert.strictEqual(result.usage.Manager.calls, 1, 'one call, for the approval itself');
  assert.ok(!s.log.some((e) => e.kind === 'send' && e.label === 'ApprovalRequest'));
});

test('a Manager that cannot decide stops honestly: the routed branch never forces the approval', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE());
  const nd = Object.keys(c.notices).find((l) => c.notices[l].by === 'Manager' && c.notices[l].kind === 'not_decided');
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 960 })],
    Manager: [act(peer(s, 'Manager', nd), nd, 'the receipt is for a different trip')],
    Finance: [JSON.stringify({ to: 'Employee', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: the Manager could not decide' })],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'Expense: 960 USD' } }, refereeSettings: null });
  assert.strictEqual(result.outcome, 'unresolved');
  assert.ok(!s.log.some((e) => e.kind === 'send' && /Approval$/.test(e.label)));
});

test('a value not supplied: the program cannot route and takes the stop path with that reason', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(EXPENSE(money({ may_be_missing: true })));
  const backend = await createBackend({ backend: 'fake', replies: {
    Employee: [act('Manager', 'Expense', { amount: 'not supplied' })],
    Finance: [JSON.stringify({ to: 'Employee', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: no amount' })],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Employee: { material: 'no amount on the form' } }, refereeSettings: null });
  assert.strictEqual(result.outcome, 'unresolved');
  const e = s.log.find((x) => x.kind === 'condition' && x.result === 'unroutable');
  assert.match(e.reason, /Expense.amount is not supplied, so the program cannot route/);
  assert.strictEqual((result.usage.Manager || {}).calls || 0, 0, 'the Manager was never asked to route');
});

test('a judgement is never taken for the role, even with one option left (a loop limit used up)', { skip: !haveNuscr }, async () => {
  // the Editor judges; "changes needed" repeats the loop at most once; with it used up, only "approve" and
  // "not decided" are left, and the Editor is still asked
  const wf = { workflow_name: 'Edit', result: { from: 'Editor', to: 'Writer' }, rules: [], steps: [
    { loop: { name: 'Round', max: 1, steps: [
      M('Writer', 'Editor', 'Draft'),
      { decision: { by: 'Editor', branches: [
        { when: 'changes needed', steps: [M('Editor', 'Writer', 'Changes'), { repeat: 'Round' }] },
        { when: 'publishable', steps: [M('Editor', 'Writer', 'Accepted')] }] } }] } }] };
  const { c, s } = await session(wf);
  const changes = optionOf(c, 'Editor', 'changes needed'); const ok = optionOf(c, 'Editor', 'publishable');
  const backend = await createBackend({ backend: 'fake', replies: {
    Writer: [act('Editor', 'Draft', 'v1'), act('Editor', 'Draft', 'v2')],
    Editor: [JSON.stringify([JSON.parse(act(peer(s, 'Editor', changes), changes, 'fix the lede')), JSON.parse(act('Writer', 'Changes', 'fix the lede'))]),
      JSON.stringify([JSON.parse(act(peer(s, 'Editor', ok), ok, 'good now')), JSON.parse(act('Writer', 'Accepted', 'ok'))])],
  } });
  const result = await runtime.run({ session: s, backend, briefs: {}, refereeSettings: null });
  assert.strictEqual(result.outcome, 'complete');
  assert.strictEqual(result.usage.Editor.calls, 2, 'asked both times');
  assert.ok(!s.log.some((e) => e.kind === 'condition' && e.auto), 'no branch was taken by code');
});

// ------------------------------------------------------------ found by the hosts of the guidance test (round 1)

test('a Date compared with a number is refused: a date without quotes is arithmetic (2026-12-20 is 1994)', () => {
  const wf = { workflow_name: 'Leave', result: { from: 'Manager', to: 'Employee' }, rules: [], steps: [
    M('Employee', 'Manager', 'LeaveRequest', { can_fail: false, fields: { first_day: { type: 'Date', source: 'material' }, last_day: { type: 'Date', source: 'material' } } }),
    { decision: { by: 'Manager', branches: [
      { when: 'outside the blackout', if: 'LeaveRequest.last_day < 2026-12-20', steps: [M('Manager', 'Employee', 'Approval')] },
      { when: 'inside the blackout', if: 'LeaveRequest.last_day >= 2026-12-20', steps: [M('Manager', 'Employee', 'Decline')] }] } }] };
  assert.match(compile(wf).errors.join('\n'), /a Date is compared with a number: write a date in quotes/);
  wf.steps[1].decision.branches.forEach((b) => { b.if = b.if.replace('2026-12-20', "'2026-12-20'"); });
  assert.ok(compile(wf).ok, (compile(wf).errors || []).join('\n'));
});

test('a verdict a role sent is a value: its words may name the branch of a routing decision', () => {
  const wf = { workflow_name: 'Verdict', result: { from: 'Writer', to: 'Fetcher' }, rules: [], steps: [
    M('Verifier', 'Writer', 'Verdict', { can_fail: false, fields: { verdict: { type: ['approved', 'declined'], source: 'decided' } } }),
    { decision: { by: 'Writer', branches: [
      { when: 'the verdict is approved', if: "Verdict.verdict == 'approved'", steps: [M('Writer', 'Fetcher', 'Report')] },
      { when: 'the verdict is declined', if: "Verdict.verdict == 'declined'", steps: [M('Writer', 'Fetcher', 'NoReport')] }] } }] };
  assert.ok(compile(wf).ok, (compile(wf).errors || []).join('\n'));
});

test('a count the intent writes in words is a number of the intent', () => {
  const { foreignNumbers } = require('../lib/commands');
  const c = { conditions: { A: 'RevisedDraft.times_sent >= 2' }, checks: {} };
  assert.deepStrictEqual(foreignNumbers(c, 'The Editor may send a draft back at most twice.'), []);
  assert.strictEqual(foreignNumbers(c, 'The Editor reviews the draft.').length, 1);
});

test('two rule sentences with the same words are each accounted for by their own quote', () => {
  const intent = require('../lib/intent');
  const text = 'RULES:\n- "a refund above 150 EUR must be approved by a finance approver before the customer is told the outcome" (your prompt)\n' +
    '- "A refund above 150 EUR must be approved by the finance approver before the customer is told the outcome." (return policy)\n';
  const wf = { rules: [
    { rule: 'a refund above 150 EUR must be approved by a finance approver before the customer is told the outcome', enforced_by: ['X'] },
    { rule: 'A refund above 150 EUR must be approved by the finance approver before the customer is told the outcome.', enforced_by: ['X'] }] };
  assert.deepStrictEqual(intent.check(text, wf).missing, []);
});

// ------------------------------------------------------------ found by the hosts of the guidance test (round 5)

test('an "ends" rule: after the rejection the process sends nothing more (a branch must not fall through)', () => {
  const wf = (inside) => ({ workflow_name: 'Budget', result: { from: 'Procurement', to: 'Requester' }, steps: [
    M('Requester', 'Procurement', 'Requisition', { can_fail: false, fields: { total: { type: 'Money', source: 'material' } } }),
    { decision: { by: 'Procurement', branches: [
      { when: 'above 10000', if: 'Requisition.total > 10000', steps: [M('Procurement', 'BudgetApprover', 'ApprovalRequest'),
        { decision: { by: 'BudgetApprover', branches: [
          { when: 'approves', steps: [M('BudgetApprover', 'Procurement', 'BudgetApproval'), ...(inside ? [M('Procurement', 'Supplier', 'Order')] : [])] },
          { when: 'rejects, with the reason', steps: [M('BudgetApprover', 'Requester', 'BudgetRejection')] }] } }] },
      { when: '10000 or less', if: 'Requisition.total <= 10000', steps: inside ? [M('Procurement', 'Supplier', 'Order')] : [] }] } },
    ...(inside ? [] : [M('Procurement', 'Supplier', 'Order')])],
    rules: [{ rule: 'If the BudgetApprover rejects, the Requester must be told and the process ends.', enforced_by: ['BudgetRejection'], ends: true }] });
  const bad = compile(wf(false));
  assert.match(bad.errors.join('\n'), /the process must end after BudgetRejection, but a path sends Order after it/);
  const good = compile(wf(true));
  assert.ok(good.ok, (good.errors || []).join('\n'));
});

test('"ends" with a list and "after": one of the messages that must follow ends the process, the other does not', () => {
  const wf = { workflow_name: 'Inspect', result: { from: 'Intake', to: 'Requester' }, steps: [
    M('Inspector', 'Intake', 'Inspection', { can_fail: false, fields: { result: { type: ['pass', 'fail'], source: 'decided' } } }),
    { decision: { by: 'Intake', branches: [
      { when: 'the inspection passed', if: "Inspection.result == 'pass'", steps: [M('Intake', 'Fulfillment', 'Delivery'), M('Intake', 'Requester', 'Charge')] },
      { when: 'the inspection failed', if: "Inspection.result == 'fail'", steps: [M('Intake', 'Requester', 'Unresolved')] }] } }],
    rules: [{ rule: 'If the inspection fails, Intake must tell Requester the service is unresolved; no delivery or charge may follow.',
      enforced_by: ['Unresolved', 'Delivery'], after: 'Inspection', ends: ['Unresolved'] }] };
  assert.ok(compile(wf).ok, (compile(wf).errors || []).join('\n'));
  const through = JSON.parse(JSON.stringify(wf));
  through.steps.push(M('Intake', 'Requester', 'Invoice'));
  assert.match(compile(through).errors.join('\n'), /the process must end after Unresolved, but a path sends Invoice after it/);
});

test('a sentence that says the process ends is refused as a non-rule: it is an "ends" rule', () => {
  const intent = require('../lib/intent');
  const p = (t) => intent.check('', { rules: [], not_rules: [{ text: t, reason: 'carried by the branch' }] }).problems;
  assert.match(p('If the BudgetApprover rejects, the Requester must be told and the process ends without a purchase.').join(), /with "ends": true/);
  assert.match(p('a rejected proposal must be reported to Requester and nothing may be shipped or charged.').join(), /says the process ends there/);
  assert.deepStrictEqual(p('No delivery or charge may occur before a passed inspection.'), []);
  assert.deepStrictEqual(p('This is a single pass; no approval, payment, retry or external lookup is part of this process.'), []);
});
