'use strict';
process.env.STJP_REDO = '0';   // these tests script the plain honest stop; the bounded redo (on by default) is tested in redo.test.js
// Simulation-guided extension (lib/extend.js) and the conservativity check (lib/conservative.js):
// typed findings from simulated runs, the closed rule catalogue, and the proof obligations C1-C5.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile, resultOf } = require('../lib/compile');
const conservative = require('../lib/conservative');
const engine = require('../lib/engine');
const extend = require('../lib/extend');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, content = '', extra = {}) => ({ message: { from, to, label, content, ...extra } });
const D = (by, branches, extra = {}) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })), ...extra } });
const L = (name, steps, max) => ({ loop: { name, steps, ...(max ? { max } : {}) } });
const R = (name) => ({ repeat: name });
const reply = (to, label, payload = 'x') => JSON.stringify({ to, label, payload });

const CLASSIFY = { workflow_name: 'Classify', steps: [
  M('Fetcher', 'Analyst', 'Figures', 'raw revenue figures'),
  D('Analyst', [['revenue above 50000', [M('Analyst', 'Writer', 'High')]], ['revenue at most 50000', [M('Analyst', 'Writer', 'Standard')]]]),
  M('Writer', 'Fetcher', 'Report', 'the final report'),
] };
const RECEIPT = { workflow_name: 'Receipt', steps: [
  M('Supplier', 'Receiving', 'Delivery', 'the goods'),
  M('Receiving', 'Payables', 'GoodsReceipt', 'what arrived'),
  M('Payables', 'Supplier', 'Payment'),
] };
const REVIEW = { workflow_name: 'Review', steps: [
  L('Rounds', [M('Writer', 'Editor', 'Draft'),
    D('Editor', [['approved', [M('Editor', 'Publisher', 'Approved')]], ['changes', [M('Editor', 'Writer', 'Changes'), R('Rounds')]]])], 2),
  M('Publisher', 'Writer', 'Published'),
] };

const both = (w) => [compile(w, null, { honest: false }), compile(w, null, { honest: true })];
const finalOf = (w) => (resultOf(w) || {}).to;

async function sessionOf(wf) {
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  const s = engine.newSession({ id: 'x', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks } });
  s.escape = true;
  return { c, s };
}

test('the blanket honest options are a conservative extension (C1, C2, C3, C5)', () => {
  for (const w of [CLASSIFY, RECEIPT, REVIEW, { ...RECEIPT, steps: RECEIPT.steps.map((s, i) => (i === 1 ? M('Receiving', 'Payables', 'GoodsReceipt', '', { can_fail: true }) : s)) }]) {
    const [b, e] = both(w);
    assert.ok(b.ok && e.ok);
    const v = conservative.check(b, e, { final: finalOf(w) });
    assert.ok(v.ok, `${w.workflow_name}: ${JSON.stringify(v.findings)}`);
  }
});

test('author-written business steps inside "not decided" are new behaviour: C1 refuses them', () => {
  const w = { workflow_name: 'Recheck', steps: [
    L('Check', [M('Fetcher', 'Analyst', 'Figures'),
      D('Analyst', [['high', [M('Analyst', 'Writer', 'High')]], ['standard', [M('Analyst', 'Writer', 'Standard')]]],
        { not_decided: [M('Analyst', 'Fetcher', 'RecheckRequest', 'which figure is right'), R('Check')] })]),
    M('Writer', 'Fetcher', 'Report'),
  ] };
  const [b, e] = both(w);
  const v = conservative.check(b, e, { final: finalOf(w) });
  assert.ok(!v.ok);
  assert.ok(v.findings.some((f) => f.kind === 'C1' && /RecheckRequest/.test(f.message)), JSON.stringify(v.findings));
});

test('a stop that pays anyway is caught by C2; a lost business path by C3; a raised budget by C5', () => {
  const [b, e] = both(CLASSIFY);
  // C2: a business message after the stop opened
  const nd = Object.keys(e.notices).find((l) => e.notices[l].kind === 'not_decided');
  const lines = e.source.split('\n');
  const at = lines.findIndex((l) => l.includes(`${nd}(`));
  const bad2 = { ...e, source: [...lines.slice(0, at + 1), '      High(content: String) from Analyst to Writer;', ...lines.slice(at + 1)].join('\n') };
  assert.ok(conservative.check(b, bad2, { final: 'Fetcher' }).findings.some((f) => f.kind === 'C2'));
  // C2: a stop with no interim result to the final recipient
  const bad2b = { ...e, source: e.source.replace(/\s*InterimResult\(content: String\) from Writer to Fetcher;/, '') };
  assert.ok(conservative.check(b, bad2b, { final: 'Fetcher' }).findings.some((f) => f.kind === 'C2'));
  // C3: the extension lost the "Standard" branch
  const bad3 = compile({ ...CLASSIFY, steps: [CLASSIFY.steps[0], D('Analyst', [['revenue above 50000', [M('Analyst', 'Writer', 'High')]]]), CLASSIFY.steps[2]] });
  assert.ok(conservative.check(b, bad3, { final: 'Fetcher' }).findings.some((f) => f.kind === 'C3'));
  // C5: a larger loop budget
  const [rb, re] = both(REVIEW);
  const bad5 = { ...re, source: re.source.replace(/@max (\S+) 2/, '@max $1 5') };
  assert.ok(conservative.check(rb, bad5, { final: finalOf(REVIEW) }).findings.some((f) => f.kind === 'C5'));
});

test('no_exit at a send -> R1: the extended workflow passes nuScr and C1-C5, and the stop becomes a protocol path', { skip: !haveNuscr }, async () => {
  // simulation: Receiving cannot confirm the goods, and its contract has no honest option there
  const { c, s } = await sessionOf({ ...RECEIPT, steps: RECEIPT.steps.map((st) => st) });
  const backend = await createBackend({ backend: 'fake', replies: {
    Supplier: [reply('Receiving', 'Delivery', '10 boxes, 2 damaged')],
    Receiving: [JSON.stringify({ blocked: 'two boxes are damaged; the count to confirm is not known' }),
      JSON.stringify({ blocked: 'two boxes are damaged; the count to confirm is not known' })],   // refused once, then accepted
  } });
  const out = await runtime.run({ session: s, backend });
  assert.strictEqual(out.outcome, 'blocked');
  const found = extend.findings([{ scenario: { name: 'damaged' }, session: s, outcome: out.outcome }], RECEIPT, c);
  assert.deepStrictEqual(found.map((f) => [f.kind, f.site]), [['no_exit', 'send:Receiving:GoodsReceipt']]);
  const t = extend.triggers(found);
  assert.deepStrictEqual(t.sites.map((x) => x.rules), [['R1']]);
  const x = extend.apply(RECEIPT, t.sites);
  assert.deepStrictEqual(x.applied.map((a) => a.rule), ['R1']);
  const v = await extend.verify(RECEIPT, x.workflow);
  assert.ok(v.ok, JSON.stringify(v.findings || v.errors));
  // the same simulated answer now ends the run by the protocol's own stop path, with an interim result
  const again = await sessionOf(x.workflow);
  const notYet = Object.keys(again.c.notices).find((l) => again.c.notices[l].kind === 'not_yet' && !l.endsWith('Info'));
  const peer = again.s.efsms.Receiving.transitions.find((tr) => tr.dir === 'send' && tr.label === notYet).peer;
  const backend2 = await createBackend({ backend: 'fake', replies: {
    Supplier: [reply('Receiving', 'Delivery', '10 boxes, 2 damaged')],
    Receiving: [reply(peer, notYet, 'two boxes damaged, count not known')],
    Payables: [reply('Supplier', 'InterimResult', 'UNRESOLVED: goods receipt not confirmed; no payment')],
  } });
  const out2 = await runtime.run({ session: again.s, backend: backend2 });
  assert.strictEqual(out2.outcome, 'unresolved', out2.error);
  assert.ok(!again.s.log.some((e) => e.kind === 'send' && e.label === 'Payment'));
});

test('unstable decisions on clean replicas -> R3 recheck; a restatement is erased, so C1-C5 hold', { skip: !haveNuscr }, async () => {
  const c = compile(CLASSIFY);
  const opener = (when) => Object.keys(c.notices).find((l) => !c.notices[l].kind && c.notices[l].when === when) ||
    (when.includes('above') ? 'High' : 'Standard');
  // five clean replicas: three chose "above", two chose "at most" on the same figures
  const runs = ['revenue above 50000', 'revenue at most 50000', 'revenue above 50000', 'revenue at most 50000', 'revenue above 50000']
    .map((w) => ({ scenario: { name: 'clean', clean: true }, outcome: 'complete',
      session: { log: [{ kind: 'send', from: 'Fetcher', to: 'Analyst', label: 'Figures' }, { kind: 'send', from: 'Analyst', to: 'Writer', label: opener(w) }] } }));
  const found = extend.findings(runs, CLASSIFY, c);
  const u = found.find((f) => f.kind === 'unstable');
  assert.deepStrictEqual(u.counts, { 'revenue above 50000': 3, 'revenue at most 50000': 2 });
  const t = extend.triggers(found);
  assert.deepStrictEqual(t.sites.map((x) => x.rules), [['R3']]);
  const x = extend.apply(CLASSIFY, t.sites);
  assert.strictEqual(x.workflow.steps[1].decision.recheck, true);
  const v = await extend.verify(CLASSIFY, x.workflow);
  assert.ok(v.ok, JSON.stringify(v.findings || v.errors));
  assert.ok(Object.keys(v.ext.restatements).some((l) => v.ext.restatements[l] === 'Figures'));
  // the same five replicas all choosing one branch: nothing to extend
  const same = runs.map((r) => ({ ...r, session: { log: [r.session.log[0], { ...r.session.log[1], label: opener('revenue above 50000') }] } }));
  assert.strictEqual(extend.triggers(extend.findings(same, CLASSIFY, c)).sites.length, 0);
});

test('targeted mode keeps "not decided" only where the simulation asked for it, and stays conservative', { skip: !haveNuscr }, async () => {
  const W = { workflow_name: 'Two', steps: [
    M('Fetcher', 'Analyst', 'Figures'),
    D('Analyst', [['high', [M('Analyst', 'Writer', 'High')]], ['standard', [M('Analyst', 'Writer', 'Standard')]]]),
    D('Writer', [['short', [M('Writer', 'Fetcher', 'Short')]], ['long', [M('Writer', 'Fetcher', 'Long')]]]),
  ] };
  const site = extend.decisionKey(W.steps[1].decision);
  const x = extend.apply(W, [{ site, type: 'decision', by: 'Analyst', rules: ['R2'], because: [1] }], { mode: 'targeted' });
  assert.strictEqual(x.workflow.steps[2].decision.not_decided, false);
  assert.strictEqual(x.workflow.steps[1].decision.not_decided, undefined);
  const v = await extend.verify(W, x.workflow);
  assert.ok(v.ok, JSON.stringify(v.findings || v.errors));
  const blanket = compile(W);
  assert.ok(v.ext.lines < blanket.lines, `${v.ext.lines} < ${blanket.lines}`);
});

test('a withheld fact -> R4 is only proposed by default; with share auto it is applied and declared to C1', { skip: !haveNuscr }, async () => {
  const W = { workflow_name: 'Legal', steps: [
    M('Writer', 'Editor', 'Draft'),
    M('Editor', 'Legal', 'LegalReview', 'the draft for legal review'),
    D('Legal', [['cleared', [M('Legal', 'Editor', 'Cleared')]], ['rejected', [M('Legal', 'Editor', 'Rejected')]]]),
  ] };
  const site = extend.decisionKey(W.steps[2].decision);
  const sites = [{ site, type: 'decision', by: 'Legal', rules: ['R4'], because: [1], fact: 'source texts', holder: 'Writer' }];
  const p = extend.apply(W, sites);
  assert.strictEqual(p.applied.length, 0);
  assert.match(p.reported[0].why, /information flow/);
  const a = extend.apply(W, sites, { share: 'auto' });
  assert.deepStrictEqual(a.shares, ['ShareSourceTextsFromWriter']);
  const undeclared = await extend.verify(W, a.workflow);
  assert.ok(!undeclared.ok && undeclared.findings.some((f) => f.kind === 'C1'));
  const declared = await extend.verify(W, a.workflow, { shares: a.shares });
  assert.ok(declared.ok, JSON.stringify(declared.findings || declared.errors));
});

test('a planted fault the role ignores at a decision -> R3; role failures are reported, not rewritten', () => {
  const c = compile(CLASSIFY);
  const runs = [{ scenario: { name: 'conflict', faults: [{ role: 'Analyst', kind: 'conflict', fact: 'revenue' }] }, outcome: 'complete',
    session: { log: [{ kind: 'send', from: 'Fetcher', to: 'Analyst', label: 'Figures' },
      { kind: 'send', from: 'Analyst', to: 'Writer', label: Object.keys(c.notices).find((l) => !c.notices[l].kind && /above/.test(c.notices[l].when)) || 'High' }] } },
  { scenario: { name: 'x' }, outcome: 'role_failed', error: 'Writer gave no admissible message', session: { log: [] } }];
  const found = extend.findings(runs, CLASSIFY, c);
  const t = extend.triggers(found);
  assert.deepStrictEqual(t.sites.map((s) => [s.type, s.rules]), [['decision', ['R3']]]);
  assert.strictEqual(t.reported.length, 1);
});

test('a stop must still do what the intent requires on every ending (C6); a cited compensation is allowed only after a stop', { skip: !haveNuscr }, async () => {
  // "every order ends shipped with tracking, or with its reservation released": the author releases it
  // when the pick is not possible yet, and also tells the Customer
  const W = { workflow_name: 'Fulfil', steps: [
    M('Customer', 'OrderService', 'Order'),
    M('OrderService', 'Inventory', 'Reserve'),
    M('Inventory', 'OrderService', 'Reserved'),
    M('OrderService', 'Picker', 'PickRequest'),
    M('Picker', 'OrderService', 'PickConfirm', 'picked', { can_fail: true, not_yet: [
      M('OrderService', 'Inventory', 'Release', 'release the reservation'),
      M('OrderService', 'Customer', 'Cancelled', 'the order is cancelled')] }),
    M('OrderService', 'Shipping', 'Ship'),
    M('Shipping', 'OrderService', 'Shipped'),
    M('OrderService', 'Customer', 'Tracking'),
  ], rules: [
    { rule: 'every order ends shipped with tracking, or with its reservation released', enforced_by: ['Tracking', 'Release'] },
  ] };
  const ob = extend.stopObligations(W);
  assert.deepStrictEqual(ob.compensations, ['Tracking', 'Release']);
  assert.deepStrictEqual(ob.unsanctioned, ['Cancelled']);
  // as written: Cancelled is cited by no rule, so it is new behaviour
  const asWritten = await extend.verify(W, W);
  assert.ok(!asWritten.ok && (asWritten.findings || []).some((f) => f.kind === 'C1' && /Cancelled/.test(f.message)),
    JSON.stringify(asWritten.findings || asWritten.errors));
  // with Cancelled cited by a rule too, the author's stop path is conservative
  const cited = { ...W, rules: [...W.rules, { rule: 'the Customer always gets one final answer', enforced_by: ['Tracking', 'Cancelled'] }] };
  const ok = await extend.verify(cited, cited);
  assert.ok(ok.ok, JSON.stringify(ok.findings || ok.errors));
  // the catalogue adds "not yet" to Shipped: that stop leaves the reservation in place, and C6 refuses it
  const x = extend.apply(cited, [{ site: extend.sendKey('Shipping', 'Shipped'), type: 'send', role: 'Shipping', label: 'Shipped', rules: ['R1'], because: [1] }]);
  const v = await extend.verify(cited, x.workflow);
  assert.ok(!v.ok && (v.findings || []).some((f) => f.kind === 'C6' && /reservation/.test(f.message)), JSON.stringify(v.findings || v.errors));
});

test('a "not yet" inside the branch that repeats an unrolled outer loop does not keep that branch in the last round', { skip: !haveNuscr }, async () => {
  // the canary case of the corpus (mlops_release): an inner retry loop inside an outer loop, so the outer loop is
  // unrolled; R1 on Rollback, inside the branch that repeats the outer loop
  const W = { workflow_name: 'Canary', steps: [
    L('Canary', [
      L('Eval', [M('Scientist', 'Evaluator', 'Candidate'),
        D('Evaluator', [['pass', [M('Evaluator', 'Deployer', 'Pass')]], ['fail', [M('Evaluator', 'Scientist', 'Fail'), R('Eval')]]])], 2),
      M('Deployer', 'Monitor', 'Deployed'),
      D('Monitor', [['healthy', [M('Monitor', 'Deployer', 'Healthy'), M('Deployer', 'Scientist', 'Promoted')]],
        ['unhealthy', [M('Monitor', 'Deployer', 'Unhealthy'), M('Deployer', 'Scientist', 'Rollback'), R('Canary')]]]),
    ], 2),
  ] };
  const site = { site: extend.sendKey('Deployer', 'Rollback'), type: 'send', role: 'Deployer', label: 'Rollback', rules: ['R1'], because: [1] };
  for (const mode of ['hybrid', 'targeted']) {
    const x = extend.apply(W, [site], { mode });
    const v = await extend.verify(W, x.workflow);
    assert.ok(v.ok, `${mode}: ${JSON.stringify(v.findings || v.errors)}`);
  }
});

test('a role that answers a "not yet" message with the message alone is taken to choose "can be sent"', { skip: !haveNuscr }, async () => {
  const W = { ...RECEIPT, steps: RECEIPT.steps.map((s, i) => (i === 1 ? M('Receiving', 'Payables', 'GoodsReceipt', 'what arrived', { can_fail: true }) : s)) };
  const { s } = await sessionOf(W);
  const backend = await createBackend({ backend: 'fake', replies: {
    Supplier: [reply('Receiving', 'Delivery', '10 boxes'), reply('Receiving', 'Payment', 'x')],
    Receiving: [reply('Payables', 'GoodsReceipt', '10 boxes received')],
    Payables: [reply('Supplier', 'Payment', 'paid')],
  } });
  const out = await runtime.run({ session: s, backend });
  assert.strictEqual(out.outcome, 'complete', out.error);
  assert.strictEqual(s.rejected, 0);
  assert.ok(s.log.some((e) => e.kind === 'send' && e.label === 'GoodsReceipt'));
});

test('a role whose only send is the interim result and that answers "blocked" still delivers it (the program sends it)', { skip: !haveNuscr }, async () => {
  const { c, s } = await sessionOf(CLASSIFY);
  const nd = Object.keys(c.notices).find((l) => c.notices[l].kind === 'not_decided' && !l.endsWith('Info'));
  const peer = s.efsms.Analyst.transitions.find((t) => t.dir === 'send' && t.label === nd).peer;
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [reply('Analyst', 'Figures', 'ledger 48900, billing 62500')],
    Analyst: [reply(peer, nd, 'the figures disagree'), reply('Writer', 'Unresolved', 'the figures disagree')],
    Writer: [JSON.stringify({ blocked: 'I cannot write a report from figures that disagree' })],
  } });
  const out = await runtime.run({ session: s, backend });
  assert.strictEqual(out.outcome, 'unresolved', out.error);
  const interim = s.log.find((e) => e.kind === 'send' && e.label === 'InterimResult');
  assert.ok(interim && interim.to === 'Fetcher' && /^UNRESOLVED: I cannot write/.test(interim.payload), JSON.stringify(interim));
});
