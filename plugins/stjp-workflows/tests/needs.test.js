'use strict';
// Information needs (lib/needs.js): a role that works from a document must hold its content when it acts
const test = require('node:test');
const assert = require('node:assert');
const needs = require('../lib/needs');
const engine = require('../lib/engine');
const { parseFsm } = require('../lib/nuscr');

// the coding team of the Claude Code benchmark, as its host wrote it: the plan goes to the Coder only
const INTENT = 'The Requester sends the ticket to the Planner. The Planner turns it into a plan and sends the plan to the Coder. ' +
  'The Coder writes the function and sends the code to the Tester. The Tester checks the code against the plan and the example ' +
  'cases, and sends TestsPassed or TestsFailed. After TestsPassed the Tester sends the tested code to the Reviewer. The Reviewer ' +
  'approves the code or requests changes.';
const BRIEFS = {
  Requester: { goal: 'Send your ticket and receive the result.', material: 'Ticket PY-1' },
  Planner: { goal: 'Write a short plan for the Coder.', material: 'Conventions: raise ValueError.' },
  Coder: { goal: 'Write the complete function the plan describes.', material: '' },
  Tester: { goal: 'Check the code you receive against the plan and your example cases.', material: "'1h' -> 3600" },
  Reviewer: { goal: 'Review tested code.', material: 'Checklist: every case in the plan is handled.' },
};
const msg = (from, to, label, extra = {}) => ({ message: { from, to, label, content: label, ...extra } });
const workflow = (carry = {}) => ({
  workflow_name: 'code change',
  steps: [
    msg('Requester', 'Planner', 'Ticket'),
    msg('Planner', 'Coder', 'Plan'),
    { loop: { name: 'Fix', max: 2, steps: [
      msg('Coder', 'Tester', 'Code', carry.Code ? { carries: carry.Code } : {}),
      { decision: { by: 'Tester', branches: [
        { when: 'every case passes', steps: [msg('Tester', 'Coder', 'TestsPassed')] },
        { when: 'a case fails', steps: [msg('Tester', 'Coder', 'TestsFailed'), { repeat: 'Fix' }] }] } }] } },
    msg('Tester', 'Reviewer', 'TestedCode', carry.TestedCode ? { carries: carry.TestedCode } : {}),
    { decision: { by: 'Reviewer', branches: [
      { when: 'approves', steps: [msg('Reviewer', 'Requester', 'Merged')] },
      { when: 'requests changes', steps: [msg('Reviewer', 'Requester', 'NotMerged')] }] } },
  ],
});

test('the needs come from the intent (the subject of "against the plan") and from the briefs', () => {
  const found = needs.needsOf(workflow(), INTENT, BRIEFS).map((n) => `${n.role}:${n.noun}`).sort();
  assert.deepStrictEqual(found, ['Coder:plan', 'Reviewer:plan', 'Tester:plan']);
  // "the code" is the Tester's own judgement's object, not a source: no need for it, nor for the example cases (no message)
  assert.ok(!found.includes('Tester:code'));
});

test('a role that acts on a plan it never received is refused, with the path and the fix', () => {
  const { problems } = needs.check(workflow(), INTENT, BRIEFS);
  assert.strictEqual(problems.length, 2);
  assert.match(problems[0], /^Tester needs the plan \(the intent: "The Tester checks the code against the plan/);
  assert.match(problems[0], /sends (TestsPassed|TestsFailed|TestedCode)(, (TestsPassed|TestsFailed|TestedCode)){2} without having received Plan/);
  assert.match(problems[0], /Planner -> Coder: Plan, Coder -> Tester: Code, Tester -> Coder: TestsPassed/);
  assert.match(problems[0], /"carries": \["Plan"\]/);
  assert.match(problems[1], /^Reviewer needs the plan \(Reviewer's brief\), but sends Merged, NotMerged/);
});

test('"carries" passes the plan on: the Coder holds it, then the Tester, then the Reviewer', () => {
  const ok = needs.check(workflow({ Code: ['Plan'], TestedCode: ['Plan'] }), INTENT, BRIEFS);
  assert.deepStrictEqual(ok.problems, []);
  // the Tester can carry the plan only once it holds it
  const early = needs.check(workflow({ TestedCode: ['Plan'] }), INTENT, BRIEFS);
  assert.ok(early.problems.some((p) => /TestedCode carries Plan, but Tester has not received Plan/.test(p)));
  assert.deepStrictEqual(needs.carriesOf(workflow({ Code: ['Plan'] })), { 'Coder>Tester>Code': ['Plan'] });
});

test('"not_needs" sets a found need aside with its reason; without a reason it stays', () => {
  const wf = { ...workflow({ Code: ['Plan'] }), not_needs: [{ role: 'Reviewer', of: 'Plan', reason: 'reviews against its checklist only' }] };
  assert.deepStrictEqual(needs.check(wf, INTENT, BRIEFS).problems, []);
  const noReason = { ...workflow({ Code: ['Plan'] }), not_needs: [{ role: 'Reviewer', of: 'Plan' }] };
  assert.strictEqual(needs.check(noReason, INTENT, BRIEFS).problems.length, 1);
});

test('asking the role that writes the document is not acting on it', () => {
  const intent = 'The Analyst checks the figures against the budget and reports to the Manager.';
  const wf = { steps: [msg('Analyst', 'Finance', 'BudgetRequest'), msg('Finance', 'Analyst', 'Budget'), msg('Analyst', 'Manager', 'Report')] };
  assert.deepStrictEqual(needs.check(wf, intent, null).problems, []);
  const skipped = { steps: [msg('Analyst', 'Manager', 'Report'), msg('Finance', 'Manager', 'Budget')] };
  assert.strictEqual(needs.check(skipped, intent, null).problems.length, 1);
});

test('a text with no document named after a source word has no needs', () => {
  const intent = 'Support checks the claim against the order record and tells the Customer. Finance pays only after approval.';
  const wf = { steps: [msg('Customer', 'Support', 'Claim'), msg('Support', 'Finance', 'Approval'), msg('Finance', 'Customer', 'Payment')] };
  assert.deepStrictEqual(needs.needsOf(wf, intent, null), []);
});

// the engine attaches a carried message word for word, and the newest one with that head noun
const FSM = {
  P: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="C!Plan()", ];\n }',
  C: 'digraph G {\n 0;\n 1;\n 2;\n 3;\n 0 -> 1 [label="P?Plan()", ];\n 1 -> 2 [label="T!Code()", ];\n 2 -> 3 [label="T?Fix()", ];\n 3 -> 2 [label="T!FixedCode()", ];\n }',
  T: 'digraph G {\n 0;\n 1;\n 2;\n 3;\n 0 -> 1 [label="C?Code()", ];\n 1 -> 2 [label="C!Fix()", ];\n 2 -> 3 [label="C?FixedCode()", ];\n 3 -> 4 [label="R!TestedCode()", ];\n }',
  R: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="T?TestedCode()", ];\n 1 -> 2 [label="Q!Merged()", ];\n }',
  Q: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="R?Merged()", ];\n }',
};
test('the program attaches what a message carries, word for word, and the newest version', () => {
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard', analysis: {
    protocol: 'P', roles: ['P', 'C', 'T', 'R', 'Q'], projections: {},
    efsms: Object.fromEntries(Object.entries(FSM).map(([r, f]) => [r, parseFsm(f)])),
    carries: { 'C>T>Code': ['Plan'], 'C>T>FixedCode': ['Plan'], 'T>R>TestedCode': ['Plan', 'Code'], 'R>Q>Merged': ['Code'] } } });
  assert.ok(engine.send(s, 'P', 'C', 'Plan', 'handle h, m, s; raise ValueError').admitted);
  assert.ok(engine.send(s, 'C', 'T', 'Code', 'def f(): pass').admitted);
  const code = s.log.filter((e) => e.kind === 'send').pop();
  assert.strictEqual(code.own, 'def f(): pass');
  assert.match(code.payload, /\[attached by the program, word for word: Plan from P\]\nhandle h, m, s; raise ValueError$/);
  assert.ok(engine.send(s, 'T', 'C', 'Fix', 'f fails on 1h').admitted);
  assert.ok(engine.send(s, 'C', 'T', 'FixedCode', 'def f(): return 3600').admitted);
  assert.ok(engine.send(s, 'T', 'R', 'TestedCode', 'all cases pass').admitted);
  const tested = s.log.filter((e) => e.kind === 'send').pop();
  // the plan the Tester received attached to the code, and the newest code (the fix), each once, without nesting
  assert.deepStrictEqual(tested.attached.map((a) => `${a.label} from ${a.from}`), ['Plan from P', 'FixedCode from C']);
  assert.strictEqual(tested.attached[1].payload, 'def f(): return 3600');
  assert.ok(!/attached by the program/.test(tested.attached[1].payload));
  // "Code" on the merge: the newest code-named message is the Tester's report, which carries the code: the code goes on
  assert.ok(engine.send(s, 'R', 'Q', 'Merged', 'approved').admitted);
  const merged = s.log.filter((e) => e.kind === 'send').pop();
  assert.deepStrictEqual(merged.attached.map(({ label, from, payload }) => ({ label, from, payload })),
    [{ label: 'FixedCode', from: 'C', payload: 'def f(): return 3600' }]);
});

// found in the long-case benchmark: a typed message (its fields as JSON text, as roles answer) that carries another one
// must stay JSON, or the program can no longer read its fields and cannot route on them ("not supplied")
test('an attachment keeps a typed payload readable: JSON text stays JSON, the fields are the sender\'s own', () => {
  const FSM2 = {
    P: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="S!PurchaseOrder()", ];\n 1 -> 2 [label="A!PurchaseOrderCopy()", ];\n }',
    S: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="P?PurchaseOrder()", ];\n }',
    A: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="P?PurchaseOrderCopy()", ];\n }',
  };
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard', analysis: {
    protocol: 'P', roles: ['P', 'S', 'A'], projections: {},
    efsms: Object.fromEntries(Object.entries(FSM2).map(([r, f]) => [r, parseFsm(f)])),
    carries: { 'P>A>PurchaseOrderCopy': ['PurchaseOrder'] } } });
  assert.ok(engine.send(s, 'P', 'S', 'PurchaseOrder', 'PO-1: 25 chairs, 12000 USD').admitted);
  const own = JSON.stringify({ total: { amount: 12000, currency: 'USD' }, quantity: 25, note: 'copy for the match' });
  assert.ok(engine.send(s, 'P', 'A', 'PurchaseOrderCopy', own).admitted);
  const copy = s.log.filter((e) => e.kind === 'send').pop();
  const parsed = JSON.parse(copy.payload);                       // still JSON
  assert.strictEqual(parsed.quantity, 25);
  assert.deepStrictEqual(parsed.total, { amount: 12000, currency: 'USD' });
  assert.deepStrictEqual(parsed.attached_by_program, { 'PurchaseOrder from P': 'PO-1: 25 chairs, 12000 USD' });
  assert.strictEqual(copy.own, own);
});
