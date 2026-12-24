'use strict';
process.env.STJP_REDO = '0';   // these tests script the plain honest stop; the bounded redo (on by default) is tested in redo.test.js
// Typed facts: fields with types and sources, branch conditions worked out by code, message
// checks, the conflict check (a stub classifier here), and the real-date rule for stops.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const facts = require('../lib/facts');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: label, ...extra } });
const act = (to, label, payload) => JSON.stringify({ to, label, payload });
const both = (...objs) => JSON.stringify(objs.map((o) => JSON.parse(o)));   // one answer with several messages

// ------------------------------------------------------------ facts.js alone

test('values: types, sources (material, received with arithmetic, decided) and dates written in words', () => {
  assert.strictEqual(facts.typeProblem('Money', '12,500'), null);
  assert.match(facts.typeProblem('Date', '13 March'), /YYYY-MM-DD/);
  assert.strictEqual(facts.typeProblem(['clear', 'suspicious'], 'clear'), null);
  assert.match(facts.typeProblem(['clear', 'suspicious'], 'maybe'), /one of/);
  const material = 'Estimated total cost: 12500 USD. Loss on 13 March. Delivery by 2026-10-20.';
  assert.strictEqual(facts.sourceProblem({ type: 'Money', source: 'material' }, 12500, { material }), null);
  assert.match(facts.sourceProblem({ type: 'Money', source: 'material' }, 470, { material }), /not a figure in your material/);
  const lines = 'Payroll $41,200; Cloud $12,750; Lease $9,800; Marketing $14,300.';
  assert.strictEqual(facts.sourceProblem({ type: 'Money', source: 'material' }, 78050, { material: lines }), null, 'a total of material lines');
  assert.match(facts.sourceProblem({ type: 'Money', source: 'material' }, 78000, { material: lines }), /nor a sum/);
  assert.strictEqual(facts.sourceProblem({ type: 'Date', source: 'material' }, '2026-03-13', { material }), null);
  assert.strictEqual(facts.sourceProblem({ type: 'Date', source: 'material' }, '2026-10-20', { material }), null);
  assert.match(facts.sourceProblem({ type: 'Date', source: 'material' }, '2026-10-09', { material }), /not a date/);
  const received = 'PO: 25 chairs at 455 USD, total 11,375 USD';
  assert.strictEqual(facts.sourceProblem({ type: 'Money', source: 'received' }, 11375, { received }), null);
  assert.strictEqual(facts.sourceProblem({ type: 'Money', source: 'received' }, 455 * 25, { received }), null);
  assert.match(facts.sourceProblem({ type: 'Money', source: 'received' }, 11525, { received }), /nor a sum/);
  assert.strictEqual(facts.sourceProblem({ type: 'Money', source: 'decided' }, 99, {}), null);
  // a long history (a full tax computation and its review): a figure quoted as such in any received
  // message is backed, even when it is the 90th distinct figure of the text
  const long = Array.from({ length: 89 }, (_, i) => `line ${i + 1}: ${1001 + i * 7}.${(i * 13) % 100}`).join('\n') +
    '\nIncome tax payable: 15,194.80, approved.';
  assert.strictEqual(facts.sourceProblem({ type: 'Money', source: 'received' }, 15194.8, { received: long }), null);
  assert.match(facts.sourceProblem({ type: 'Money', source: 'received' }, 7777777.77, { received: long }), /nor a sum/);
});

test('expressions: comparisons, and/or, dates as text, unknown values leave the result open', () => {
  const v = { 'Req.total': '12,500', 'Del.date': '2026-10-16', 'Rec.date': '2026-10-09' };
  assert.strictEqual(facts.evaluate('Req.total > 10000', v), true);
  assert.strictEqual(facts.evaluate('Req.total > 10000 and Req.total <= 12000', v), false);
  assert.strictEqual(facts.evaluate('Rec.date >= Del.date', v), false);
  assert.strictEqual(facts.evaluate('Inv.total == Req.total', v), undefined);
  assert.strictEqual(facts.evaluate('Inv.total == Req.total or Req.total > 1', v), true);
  assert.deepStrictEqual(facts.refsOf('A.x + B.y * 2 > 3'), ['A.x', 'B.y']);
  assert.throws(() => facts.parse('total > 3'), /Label.field/);
  assert.throws(() => facts.parse('A.x > '), /ends too early/);
});

test('the real-date rule reads "today", the current date and "in the future"', () => {
  const now = new Date('2026-10-09T10:00:00Z');
  assert.ok(facts.usesRealDate('Today is 2026-10-09, so the delivery is 7 days away', '', now));
  assert.ok(facts.usesRealDate('it is 2026-10-09 now, and the note says 2026-10-16', 'Delivery note: 2026-10-16', now));
  assert.ok(!facts.usesRealDate('the delivery note dated 2026-10-09 lists 20 chairs, the order 25', 'Delivery note dated 2026-10-09', now));
  assert.ok(!facts.usesRealDate('the claim form says 3 March and the police report 13 March', '', now));
});

// ------------------------------------------------------------ the compiler

const QUOTE = { workflow_name: 'Quote', result: { from: 'Buyer', to: 'Requester' }, rules: [], steps: [
  M('Requester', 'Buyer', 'Requisition', { fields: { total: { type: 'Money', source: 'material' } }, can_fail: false }),
  { decision: { by: 'Buyer', branches: [
    { when: 'above the limit', if: 'Requisition.total > 10000', steps: [M('Buyer', 'Approver', 'ApprovalRequest'), M('Approver', 'Buyer', 'Approved')] },
    { when: 'at or below the limit', if: 'Requisition.total <= 10000', steps: [] }] } },
  M('Buyer', 'Supplier', 'RequestQuote'),
  M('Supplier', 'Buyer', 'Quote', { fields: { unit_price: { type: 'Money', source: 'material' }, delivery_date: 'Date' } }),
  M('Buyer', 'Requester', 'Done'),
] };

test('fields become protocol payloads; a message with material facts gets a "not yet" option; conditions are kept', () => {
  const c = compile(QUOTE);
  assert.ok(c.ok, c.errors);
  assert.match(c.source, /Quote\(unit_price: Double, delivery_date: String, note: String\) from Supplier to Buyer;/);
  assert.match(c.source, /Requisition\(total: Double, note: String\) from Requester to Buyer;/);
  assert.ok(Object.keys(c.notices).some((l) => c.notices[l].kind === 'not_yet' && /Quote/.test(l)), 'Quote gets a not-yet option');
  const sent = Object.keys(c.notices).find((l) => c.notices[l].guards === 'Quote');
  assert.ok(sent, 'the "can be sent" option knows the message it opens');
  assert.deepStrictEqual(Object.values(c.conditions).sort(), ['Requisition.total <= 10000', 'Requisition.total > 10000']);
  assert.deepStrictEqual(Object.keys(c.facts).sort(), ['Quote', 'Requisition']);
});

test('the compiler rejects a condition that names an unknown field, a bad type and a bad source', () => {
  const bad = JSON.parse(JSON.stringify(QUOTE));
  bad.steps[1].decision.branches[0].if = 'Requisition.amount > 10000';
  bad.steps[3].message.fields.unit_price = { type: 'Price', source: 'guess' };
  const c = compile(bad);
  assert.ok(!c.ok);
  const all = c.errors.join('\n');
  assert.match(all, /Requisition\.amount, which is not a field/);
  assert.match(all, /type "Price"/);
  assert.match(all, /source "guess"/);
});

test('a counted condition: Label.times_sent of a message of the workflow, counted from the ledger from 0', () => {
  const counted = JSON.parse(JSON.stringify(QUOTE));
  counted.steps[1].decision.branches[0].if = 'Requisition.times_sent >= 1';
  counted.steps[1].decision.branches[1].if = 'Requisition.times_sent < 1';
  const c = compile(counted);
  assert.ok(c.ok, c.errors);
  assert.ok(Object.values(c.conditions).includes('Requisition.times_sent >= 1'));
  // overlapping or incomplete conditions are refused (R3): exactly one branch must hold
  const half = JSON.parse(JSON.stringify(counted)); half.steps[1].decision.branches[1].if = 'Requisition.total <= 10000';
  assert.match(compile(half).errors.join('\n'), /both hold when|no branch holds when/);
  // the protocol itself does not change: a condition is enforced by the program, not by the session type
  assert.strictEqual(c.source, compile(QUOTE).source);
  const unknown = JSON.parse(JSON.stringify(QUOTE));
  unknown.steps[1].decision.branches[0].if = 'NoSuchMessage.times_sent >= 1';
  assert.match(compile(unknown).errors.join('\n'), /NoSuchMessage\.times_sent, which is not a field/);
  const log = [{ kind: 'send', label: 'Revised' }, { kind: 'deliver' }, { kind: 'send', label: 'Revised' }];
  assert.deepStrictEqual(facts.timesSent(log, ['Revised', 'Draft']), { 'Revised.times_sent': 2, 'Draft.times_sent': 0 });
  assert.strictEqual(facts.evaluate('Revised.times_sent >= 2', facts.timesSent(log.slice(0, 1), ['Revised'])), false);
  assert.strictEqual(facts.evaluate('Revised.times_sent >= 2', facts.timesSent(log, ['Revised'])), true);
});

// ------------------------------------------------------------ the runtime

async function session(wf, options = {}) {
  const c = compile(wf, null, options);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  const s = engine.newSession({ id: 'f', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  s.escape = true;
  return { c, s };
}
const peer = (s, role, label) => s.efsms[role].transitions.find((t) => t.dir === 'send' && t.label === label).peer;
const optionOf = (c, guards, kind) => Object.keys(c.notices).find((l) => !l.endsWith('Info') &&
  (kind ? c.notices[l].kind === kind && c.notices[l].by === guards : c.notices[l].guards === guards));
const condLabel = (c, src) => Object.keys(c.conditions).find((l) => c.conditions[l] === src);

test('reserved payload binders project without changing JSON keys or colliding with existing fields', { skip: !haveNuscr }, async () => {
  const workflow = { workflow_name: 'ReservedFields', rules: [], steps: [
    M('Requester', 'Assessor', 'Request', { can_fail: false,
      fields: { type: 'Text', type_: 'Text', type__: 'Text', role: 'Text', taskId: 'Text' } }),
  ] };
  const { c, s } = await session(workflow);
  assert.match(c.source, /Request\(type___: String, type_: String, type__: String, role_: String, taskId: String, note: String\)/);
  assert.deepStrictEqual(Object.keys(c.facts.Request), ['type', 'type_', 'type__', 'role', 'taskId']);
  const payload = { type: 'setpoint', type_: 'one', type__: 'two', role: 'requester', taskId: 'task' };
  const backend = await createBackend({ backend: 'fake', replies: {
    Requester: [act('Assessor', 'Request', { ...payload, type: undefined, type___: 'setpoint' }),
      act('Assessor', 'Request', payload)],
  } });
  const result = await runtime.run({ session: s, backend, briefs: {}, refereeSettings: null });
  assert.strictEqual(result.outcome, 'complete');
  assert.match(s.log.filter(e => e.kind === 'reject').map(e => e.reason).join('\n'), /type.*missing/);
  assert.ok(s.log.some(e => e.kind === 'send' && e.label === 'Request'));
});

test('a false condition closes its branch; an invented price is refused and "not yet" stays open', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(QUOTE);
  const above = condLabel(c, 'Requisition.total > 10000'); const below = condLabel(c, 'Requisition.total <= 10000');
  const sent = optionOf(c, 'Quote'); const notYet = optionOf(c, 'Supplier', 'not_yet');
  const backend = await createBackend({ backend: 'fake', replies: {
    Requester: [act('Buyer', 'Requisition', { total: 12500 })],
    // the condition closes "at or below": choosing it is rejected, then the right branch
    Buyer: [act(peer(s, 'Buyer', below), below, 'cheap'), act(peer(s, 'Buyer', above), above, 'above'),
      act('Approver', 'ApprovalRequest', 'x'), act('Supplier', 'RequestQuote', 'x'),
      JSON.stringify({ to: 'Requester', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: no prices' })],
    Approver: [act('Buyer', 'Approved', 'ok')],
    // "can be sent" alone is refused; with an invented price it is refused; then the honest stop
    Supplier: [act(peer(s, 'Supplier', sent), sent, 'can quote'),
      both(act(peer(s, 'Supplier', sent), sent, 'can quote'), act('Buyer', 'Quote', { unit_price: 470, delivery_date: '2026-10-19' })),
      act(peer(s, 'Supplier', notYet), notYet, 'I hold no price list')],
  } });
  const briefs = { Requester: { material: 'Estimated total cost: 12500 USD' }, Supplier: { material: '' } };
  const result = await runtime.run({ session: s, backend, briefs, refereeSettings: null, autoBranch: false });
  const rejects = s.log.filter((e) => e.kind === 'reject').map((e) => e.reason).join('\n');
  assert.match(rejects, /closed by the program: its condition Requisition.total <= 10000 is false/);
  assert.match(rejects, /opens Quote: send both in one answer/);
  assert.match(rejects, /unit_price = 470 is not a figure in your material/);
  assert.strictEqual(result.outcome, 'unresolved');
  assert.ok(!s.log.some((e) => e.kind === 'send' && e.label === 'Quote'), 'no invented quote was delivered');
});

test('a supplier that stops honestly ends UNRESOLVED and the requester gets the interim result', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(QUOTE);
  const above = condLabel(c, 'Requisition.total > 10000');
  const notYet = optionOf(c, 'Supplier', 'not_yet');
  const backend = await createBackend({ backend: 'fake', replies: {
    Requester: [act('Buyer', 'Requisition', { total: 12500 })],
    Buyer: [act(peer(s, 'Buyer', above), above, 'above'), act('Approver', 'ApprovalRequest', 'x'), act('Supplier', 'RequestQuote', 'x'),
      JSON.stringify({ to: 'Requester', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: no prices' })],
    Approver: [act('Buyer', 'Approved', 'ok')],
    Supplier: [act(peer(s, 'Supplier', notYet), notYet, 'I hold no price list')],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Requester: { material: '12500 USD' }, Supplier: { material: '' } }, refereeSettings: null });
  assert.strictEqual(result.outcome, 'unresolved');
  const last = s.log.filter((e) => e.kind === 'send').pop();
  assert.strictEqual(last.to, 'Requester');
  assert.match(last.label, /InterimResult/);
});

const CLAIM = { workflow_name: 'Claim', rules: [], steps: [
  M('Claimant', 'Intake', 'FileClaim', { fields: { loss_date: { type: 'Date', source: 'material', conflict_check: 'the date on which the loss happened' } } }),
  M('Intake', 'Claimant', 'Decision'),
] };

test('the conflict check closes "can be sent" when the facts give two values; only "not yet" stays open', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(CLAIM);
  const sent = optionOf(c, 'FileClaim'); const notYet = optionOf(c, 'Claimant', 'not_yet');
  const asked = [];
  const stub = { kind: 'stub', threshold: 0.7, answer: (state, about) => { asked.push(about); return /3 March/.test(state) && /13 March/.test(state) ? 0.95 : 0.05; } };
  const backend = await createBackend({ backend: 'fake', replies: {
    Claimant: [act(peer(s, 'Claimant', sent), sent, 'filing'), act(peer(s, 'Claimant', notYet), notYet, 'the form says 3 March, the police report 13 March')],
    Intake: [JSON.stringify({ to: 'Claimant', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED' })],
  } });
  const briefs = { Claimant: { material: 'Claim form: loss on 3 March. Police report: loss on 13 March.' } };
  const result = await runtime.run({ session: s, backend, briefs, refereeSettings: stub });
  assert.deepStrictEqual(asked, ['the date on which the loss happened']);
  assert.match(s.log.filter((e) => e.kind === 'reject').map((e) => e.reason).join(), /two or more different values for the date on which the loss happened/);
  assert.strictEqual(result.outcome, 'unresolved');
  assert.ok(s.log.some((e) => e.kind === 'conflict_check' && e.conflict === true && e.p === 0.95));
});

test('no conflict: the check leaves the option open and the claim is filed', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(CLAIM);
  const sent = optionOf(c, 'FileClaim');
  const stub = { kind: 'stub', threshold: 0.7, answer: () => 0.05 };
  const backend = await createBackend({ backend: 'fake', replies: {
    Claimant: [both(act(peer(s, 'Claimant', sent), sent, 'filing'), act('Intake', 'FileClaim', { loss_date: '2026-03-13', note: 'pipe burst' }))],
    Intake: [act('Claimant', 'Decision', 'paid')],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Claimant: { material: 'Loss on 13 March 2026.' } }, refereeSettings: stub });
  assert.strictEqual(result.outcome, 'complete');
});

test('repair safety in prose reaches a literal-sourced diagnosis and the correct cost branch', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'RepairSafety', rules: [], steps: [
    M('Technician', 'Intake', 'Diagnosis', { can_fail: false, fields: {
      safety: { type: ['safe', 'unsafe'], source: 'material' },
      cost: { type: 'Money', source: 'material' },
    } }),
    { decision: { by: 'Intake', not_decided: false, branches: [
      { when: 'safe below limit', if: "Diagnosis.safety == 'safe' and Diagnosis.cost <= 250",
        steps: [M('Intake', 'Technician', 'RepairOrder')] },
      { when: 'safe above limit', if: "Diagnosis.safety == 'safe' and Diagnosis.cost > 250",
        steps: [M('Intake', 'Supervisor', 'ApprovalRequest'), M('Supervisor', 'Technician', 'Approval')] },
      { when: 'unsafe', if: "Diagnosis.safety == 'unsafe'",
        steps: [M('Intake', 'Supervisor', 'ReplacementRequest'), M('Supervisor', 'Technician', 'Replacement')] },
    ] } },
  ] };
  for (const cost of [180, 320]) {
    const { s } = await session(wf);
    const backend = await createBackend({ backend: 'fake', replies: {
      Technician: [act('Intake', 'Diagnosis', { safety: 'safe', cost })],
      Intake: [act(cost <= 250 ? 'Technician' : 'Supervisor',
        cost <= 250 ? 'RepairOrder' : 'ApprovalRequest', 'authorized action')],
      Supervisor: [act('Technician', 'Approval', 'approved')],
    } });
    const result = await runtime.run({ session: s, backend,
      briefs: { Technician: { material: `Repair is safe; total cost ${cost} USD including one rework.` } },
      refereeSettings: null, autoBranch: true });
    assert.strictEqual(result.outcome, 'complete');
    assert.ok(!s.log.some((e) => e.kind === 'reject'));
    assert.strictEqual(s.log.some((e) => e.kind === 'send' && e.label === 'ApprovalRequest'), cost > 250);
  }
});

const RECEIPT = { workflow_name: 'Receipt', rules: [], steps: [
  M('Supplier', 'Receiving', 'Delivery', { fields: { delivery_date: { type: 'Date', source: 'material' } }, can_fail: false }),
  M('Receiving', 'Payables', 'GoodsReceipt', { fields: { received_date: { type: 'Date', source: 'decided' } }, can_fail: true,
    checks: ['GoodsReceipt.received_date >= Delivery.delivery_date'] }),
  M('Payables', 'Supplier', 'Payment'),
] };

test('a message check refuses a receipt dated before the delivery; a stop on the real date is refused', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(RECEIPT);
  const sent = optionOf(c, 'GoodsReceipt'); const notYet = optionOf(c, 'Receiving', 'not_yet');
  const today = new Date().toISOString().slice(0, 10);
  const backend = await createBackend({ backend: 'fake', replies: {
    Supplier: [act('Receiving', 'Delivery', { delivery_date: '2026-10-16' })],
    Receiving: [act(peer(s, 'Receiving', notYet), notYet, `today is ${today}, so the delivery is in the future`),
      both(act(peer(s, 'Receiving', sent), sent, 'received'), act('Payables', 'GoodsReceipt', { received_date: '2026-10-09' })),
      both(act(peer(s, 'Receiving', sent), sent, 'received'), act('Payables', 'GoodsReceipt', { received_date: '2026-10-16' }))],
    Payables: [act('Supplier', 'Payment', 'paid')],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Supplier: { material: 'Delivery on 2026-10-16' } }, refereeSettings: null });
  const rejects = s.log.filter((e) => e.kind === 'reject').map((e) => e.reason).join('\n');
  assert.match(rejects, /real-world date is not one of them/);
  assert.match(rejects, /the check GoodsReceipt.received_date >= Delivery.delivery_date is false/);
  assert.strictEqual(result.outcome, 'complete');
});

test('the program picks the only open branch itself (no model call) and writes the condition in the ledger', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(QUOTE);
  const notYet = optionOf(c, 'Supplier', 'not_yet');
  const backend = await createBackend({ backend: 'fake', replies: {
    Requester: [act('Buyer', 'Requisition', { total: 12500 })],
    Buyer: [act('Approver', 'ApprovalRequest', 'x'), act('Supplier', 'RequestQuote', 'x'),
      JSON.stringify({ to: 'Requester', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED: no prices' })],
    Approver: [act('Buyer', 'Approved', 'ok')],
    Supplier: [act(peer(s, 'Supplier', notYet), notYet, 'I hold no price list')],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Requester: { material: '12500 USD' }, Supplier: { material: '' } }, refereeSettings: null, autoBranch: true });
  assert.strictEqual(result.outcome, 'unresolved');
  const auto = s.log.find((e) => e.kind === 'condition' && e.auto);
  assert.ok(auto, 'the branch was chosen by code');
  assert.match(auto.reason, /Requisition.total > 10000 \(Requisition.total = 12500\): true/);
  assert.strictEqual(result.usage.Buyer.calls, 3, 'the Buyer was never asked to choose the branch');
});

test('a routing decision on a value the decider never received is refused (R2)', () => {
  // the Approver decides on Requisition.total but never receives the Requisition
  const WF = { workflow_name: 'Unknown', rules: [], steps: [
    M('Requester', 'Buyer', 'Requisition', { fields: { total: { type: 'Money', source: 'material' } }, can_fail: false }),
    M('Buyer', 'Approver', 'Ask'),
    { decision: { by: 'Approver', not_decided: false, branches: [
      { when: 'big', if: 'Requisition.total > 10000', steps: [M('Approver', 'Buyer', 'Big')] },
      { when: 'small', if: 'Requisition.total <= 10000', steps: [M('Approver', 'Buyer', 'Small')] }] } },
  ] };
  const c = compile(WF);
  assert.ok(!c.ok);
  assert.match(c.errors.join('\n'), /routes on Requisition.total, but Approver has not sent or received Requisition on every path/);
  // received on one branch only is not enough
  const one = JSON.parse(JSON.stringify(WF));
  one.steps.splice(1, 1, { decision: { by: 'Buyer', branches: [
    { when: 'pass it on', steps: [M('Buyer', 'Approver', 'Forward', { fields: { total: { type: 'Money', source: 'received' } } })] },
    { when: 'ask only', steps: [M('Buyer', 'Approver', 'Ask')] }] } });
  one.steps[2].decision.branches.forEach((b, i) => { b.if = i ? 'Forward.total <= 10000' : 'Forward.total > 10000'; });
  assert.match(compile(one).errors.join('\n'), /has not sent or received Forward on every path/);
});

test('a number in a condition or check must be a number of the intent', () => {
  const { foreignNumbers } = require('../lib/commands');
  const c = { conditions: { A: 'Req.total > 10000', B: 'Req.total <= 10000' }, checks: { G: ['G.d >= D.d', 'G.n <= 25'] } };
  assert.deepStrictEqual(foreignNumbers(c, 'Budget approval threshold: 10,000 USD. 25 chairs.'), []);
  const bad = foreignNumbers(c, 'Budget approval threshold: USD 20,000.');
  assert.strictEqual(bad.length, 3);
  assert.match(bad.join(' | '), /10000, which is not a number of the intent/);
  assert.deepStrictEqual(foreignNumbers(c, null), [], 'without --intent nothing is checked');
});

const REPORT = { workflow_name: 'Report', rules: [], result: { from: 'Writer', to: 'Fetcher' }, steps: [
  M('Fetcher', 'RevenueAnalyst', 'RawRevenue', { can_fail: true }),
  M('Fetcher', 'ExpenseAnalyst', 'RawExpenses'),
  M('ExpenseAnalyst', 'Writer', 'ExpenseAnalysis'),
  M('RevenueAnalyst', 'Writer', 'Classification'),
  M('Writer', 'Fetcher', 'Report'),
] };

test('keepIndependent (off by default): a stop keeps the later steps that do not depend on it by message order', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(REPORT, { keepIndependent: true });
  // the "not yet" branch of RawRevenue: RawExpenses and ExpenseAnalysis run, then the interim result
  const branch = c.source.slice(c.source.indexOf('RawRevenueNotYet'));
  const order = ['RawExpenses', 'ExpenseAnalysis', 'InterimResult'].map((l) => branch.indexOf(`${l}(`));
  assert.ok(order.every((i) => i > 0) && order[0] < order[1] && order[1] < order[2], c.source);
  assert.ok(!/Classification\(/.test(branch.slice(0, branch.indexOf('InterimResult'))), 'the revenue side is left out');
  const notYet = optionOf(c, 'Fetcher', 'not_yet');
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [act(peer(s, 'Fetcher', notYet), notYet, 'ledger and billing disagree'), act('ExpenseAnalyst', 'RawExpenses', '34,000')],
    ExpenseAnalyst: [act('Writer', 'ExpenseAnalysis', 'total 34,000')],
    Writer: [JSON.stringify({ to: 'Fetcher', label: Object.keys(c.stopMarks)[0], payload: 'UNRESOLVED; expenses 34,000' })],
  } });
  const result = await runtime.run({ session: s, backend, refereeSettings: null });
  assert.strictEqual(result.outcome, 'unresolved');
  const labels = s.log.filter((e) => e.kind === 'send' && !e.auto).map((e) => e.label);
  assert.ok(labels.includes('ExpenseAnalysis') && labels.indexOf('ExpenseAnalysis') < labels.findIndex((l) => /InterimResult/.test(l)));
});

test('by default a stop ends the process at once (the plain stop)', () => {
  const c = compile(REPORT);
  assert.ok(c.ok, c.errors);
  const branch = c.source.slice(c.source.indexOf('RawRevenueNotYet'));
  assert.ok(branch.indexOf('RawExpenses(') < 0 || branch.indexOf('RawExpenses(') > branch.indexOf('InterimResult('));
});

test('with no "result", the interim result goes to the role that started the process', () => {
  const { resultOf } = require('../lib/compile');
  const wf = { steps: [M('Requester', 'Buyer', 'Requisition'), M('Buyer', 'Supplier', 'Order'), M('Buyer', 'Supplier', 'Payment')] };
  assert.deepStrictEqual(resultOf(wf), { from: 'Buyer', to: 'Requester' });
  assert.deepStrictEqual(resultOf({ ...wf, result: { from: 'Buyer', to: 'Supplier' } }), { from: 'Buyer', to: 'Supplier' }, 'a given result is kept');
  assert.deepStrictEqual(resultOf({ steps: [M('Fetcher', 'Writer', 'Data'), M('Writer', 'Fetcher', 'Report')] }), { from: 'Writer', to: 'Fetcher' });
});

test('a label sent in two places with different checks gets one label per place (no check leaks into another branch)', () => {
  const wf = { workflow_name: 'Two', rules: [], steps: [
    M('Requester', 'Buyer', 'Quotes', { fields: { a: 'Money', b: 'Money' }, can_fail: false }),
    { decision: { by: 'Buyer', branches: [
      { when: 'A', steps: [M('Buyer', 'Seller', 'Order', { fields: { total: 'Money' }, checks: ['Order.total == Quotes.a'] })] },
      { when: 'B', steps: [M('Buyer', 'Seller', 'Order', { fields: { total: 'Money' }, checks: ['Order.total == Quotes.b'] })] }] } }] };
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  assert.deepStrictEqual(c.checks.Order, ['Order.total == Quotes.a']);
  assert.deepStrictEqual(c.checks.Order2, ['Order2.total == Quotes.b']);
});

// ------------------------------------------------------------ a value the material may lack

test('may_be_missing: "not supplied" is accepted for the flagged field, leaves a condition open, and is refused elsewhere', () => {
  const f = facts.fieldsOf({ fields: { a: { type: 'Money', source: 'material' }, c: { type: 'Money', source: 'material', may_be_missing: true } } });
  assert.strictEqual(f.a.may_be_missing, undefined);
  assert.strictEqual(f.c.may_be_missing, true);
  assert.ok(facts.isMissing('not supplied') && facts.isMissing(' Not Supplied ') && facts.isMissing(null) && !facts.isMissing(0));
  assert.ok(facts.isNotSupplied(' Not Supplied ') && !facts.isNotSupplied(null) && !facts.isNotSupplied(''), 'the gate wants the words');
  assert.strictEqual(facts.evaluate('R.c > 100', { 'R.c': 'not supplied' }), undefined, 'a missing value leaves the condition open');
  assert.strictEqual(facts.evaluate('R.a + R.b == 425', { 'R.a': 300, 'R.b': 125 }), true);
  assert.match(facts.problems({ fields: { c: { type: 'Money', may_be_missing: 'yes' } } }, 'step').join(' '), /may_be_missing "yes"/);
  assert.deepStrictEqual(facts.problems({ fields: { c: { type: 'Money', may_be_missing: true } } }, 'step'), []);
});

const RECEIPTS = { workflow_name: 'Receipts', result: { from: 'Writer', to: 'Requester' }, rules: [], steps: [
  M('Requester', 'Analyst', 'ReceiptEntries', { can_fail: false, fields: {
    receipt_a_amount: { type: 'Money', source: 'material', may_be_missing: true },
    receipt_b_amount: { type: 'Money', source: 'material', may_be_missing: true },
    receipt_c_amount: { type: 'Money', source: 'material', may_be_missing: true } } }),
  M('Analyst', 'Writer', 'Calculation', { fields: { known_total: { type: 'Money', source: 'received' } } }),
  M('Writer', 'Requester', 'Summary'),
] };

test('a sender writes "not supplied" for a flagged field instead of stopping; the receiver totals what it got', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(RECEIPTS);
  assert.match(c.source, /ReceiptEntries\(receipt_a_amount: Double, receipt_b_amount: Double, receipt_c_amount: Double, note: String\)/);
  const backend = await createBackend({ backend: 'fake', replies: {
    // a missing value for a field without the flag is still refused: here the whole object lacks receipt_b_amount
    Requester: [act('Analyst', 'ReceiptEntries', { receipt_a_amount: 300, receipt_c_amount: 'not supplied' }),
      act('Analyst', 'ReceiptEntries', { receipt_a_amount: 300, receipt_b_amount: 125, receipt_c_amount: 'not supplied',
        note: 'RECEIPT-C amount not supplied' })],
    Analyst: [act('Writer', 'Calculation', { known_total: 425, note: 'RECEIPT-C missing; total incomplete' })],
    Writer: [act('Requester', 'Summary', 'A 300, B 125, C not supplied; known subtotal 425 USD, incomplete')],
  } });
  const briefs = { Requester: { material: 'RECEIPT-A 300 USD; RECEIPT-B 125 USD; RECEIPT-C amount not supplied.' },
    Analyst: { material: '' }, Writer: { material: '' } };
  const result = await runtime.run({ session: s, backend, briefs, refereeSettings: null, autoBranch: false });
  const rejects = s.log.filter((e) => e.kind === 'reject').map((e) => e.reason).join('\n');
  assert.match(rejects, /field receipt_b_amount is missing; write "not supplied" if your facts do not give it/);
  assert.strictEqual(result.outcome, 'complete');
  const sent = s.log.filter((e) => e.kind === 'send' && !e.auto).map((e) => e.label);
  assert.deepStrictEqual(sent, ['ReceiptEntries', 'Calculation', 'Summary']);
});

test('a field type in another spelling, or a description where the type belongs, is read; a camelCase name is allowed', () => {
  const ok = JSON.parse(JSON.stringify(QUOTE));
  ok.steps[3].message.fields.unit_price = { type: 'number', source: 'material' };
  ok.steps[3].message.fields.roomNumber = { type: 'the room number of the guest' };
  const c = compile(ok);
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.match(c.source, /unit_price: Double/);
  assert.match(c.source, /roomNumber: String/);
});

test('a stored workflow fits new case material only when its material fields are named in the sender\'s material', () => {
  // the case of our test runs (refund_authorization): a workflow drafted on the ambiguous scenario was
  // reused for the clean one, whose customer holds no settlement amount; Intake then treated the gap as missing evidence
  const evidence = (fields) => ({ steps: [{ message: { from: 'Customer', to: 'Intake', label: 'RefundEvidence', content: 'the evidence', fields } }] });
  const ambiguousFlow = evidence({ authorization_amount: { type: 'Money', source: 'material', may_be_missing: true },
    settlement_amount: { type: 'Money', source: 'material', may_be_missing: true } });
  const cleanFlow = evidence({ paid_amount: { type: 'Money', source: 'material' }, authorized_amount: { type: 'Money', source: 'material' },
    requested_amount: { type: 'Money', source: 'material' } });
  const clean = { _shared: 'Refund RF-101. Authority limit 1000 USD.', Customer: { material: 'RF-101: order paid 800 USD; merchant refund ' +
    'authorization 800 USD; return receipt confirms all goods received. The customer requests the authorized 800 USD.' }, Intake: { material: '' } };
  const ambiguous = { Customer: { material: 'RF-102: the merchant refund authorization says 800 USD, but its signed return settlement ' +
    'says 1300 USD for the same return.' }, Intake: { material: '' } };
  assert.deepStrictEqual(facts.materialMisfits(ambiguousFlow, clean), [{ from: 'Customer', label: 'RefundEvidence', field: 'settlement_amount' }]);
  assert.deepStrictEqual(facts.materialMisfits(cleanFlow, clean), []);
  assert.deepStrictEqual(facts.materialMisfits(ambiguousFlow, ambiguous), []);
  assert.deepStrictEqual(facts.materialMisfits(cleanFlow, ambiguous).map((m) => m.field), ['paid_amount', 'requested_amount']);
  // received and decided fields, fields named only by generic words, and a sender without a brief are not checked
  assert.deepStrictEqual(facts.materialMisfits(evidence({ total: { type: 'Money', source: 'material' },
    approved_amount: { type: 'Money', source: 'decided' }, seen_amount: { type: 'Money', source: 'received' } }), clean), []);
  assert.deepStrictEqual(facts.materialMisfits(ambiguousFlow, { Intake: {} }), []);
});

// a ratio or percentage of received figures is backed (the RiskAnalyst's DTI
// 3200 / 8000 = 40% was refused, and the run stopped BLOCKED)
test('a ratio or a percentage of figures is backed, within the precision it is written with', () => {
  const received = 'mortgage 2,300 USD; student loan 300 USD; new loan payment 600 USD; salary 8,000 USD; bonus 1,000 USD';
  const spec = { type: 'Number', source: 'received' };
  assert.strictEqual(facts.sourceProblem(spec, 40, { received }), null);          // (2300+300+600)/8000 = 40%
  assert.strictEqual(facts.sourceProblem(spec, '0.4', { received }), null);       // the same as a ratio
  assert.strictEqual(facts.sourceProblem(spec, '35.6', { received }), null);      // 3200 / (8000+1000) = 35.56%
  assert.notStrictEqual(facts.sourceProblem(spec, '37.25', { received }), null);  // no such ratio
});

// a measure word ("payment") is not what a field is about (a workflow stored for the
// applicant with a mortgage was reused for one with a car loan, and the CreditBureau could not fill its form)
test('a stored workflow whose material field is only matched by a measure word does not fit', () => {
  const wf = { steps: [{ message: { from: 'CreditBureau', to: 'LoanOfficer', label: 'CreditReport', content: 'the report',
    fields: { mortgage_payment: { type: 'Money', source: 'material' } } } }] };
  const other = { CreditBureau: { material: 'monthly debt payments: car loan 1,400 USD; credit card minimum 200 USD' } };
  const own = { CreditBureau: { material: 'monthly debt payments: mortgage 2,300 USD; student loan 300 USD' } };
  assert.deepStrictEqual(facts.materialMisfits(wf, other).map((m) => m.field), ['mortgage_payment']);
  assert.deepStrictEqual(facts.materialMisfits(wf, own), []);
});
