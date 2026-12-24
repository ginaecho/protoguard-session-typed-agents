'use strict';
// The helper: where a judgement would stop plainly, the deciding role asks a role
// outside the business. The helper stops the process (the plain stop, carried to every role) or has it redo from an
// earlier message of the same list, never back across an outcome; one consultation per site.
delete process.env.STJP_REDO;
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const conservative = require('../lib/conservative');
const availability = require('../lib/availability');
const { requiredOutcomes } = require('../lib/extend');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: label, ...extra } });
const act = (to, label, payload) => ({ to, label, payload });
const CLAIM = () => ({ workflow_name: 'Claim', result: { from: 'Payer', to: 'Claimant' }, rules: [], steps: [
  M('Claimant', 'Intake', 'Claim'), M('Intake', 'Assessor', 'CaseFile'), M('Lab', 'Assessor', 'Report'),
  { decision: { by: 'Assessor', branches: [
    { when: 'approves', steps: [M('Assessor', 'Payer', 'Approval'), M('Payer', 'Claimant', 'Payment')] },
    { when: 'denies, with the reason', steps: [M('Assessor', 'Claimant', 'Denial')] }] } }] });
const helperBranches = (c) => Object.values(c.notices).filter((n) => n.by === 'Helper').map((n) => n.when);

test('compile: the Assessor may ask the helper; the helper stops, or redoes from the report or from the case file', { skip: !haveNuscr }, async () => {
  const c = compile(CLAIM(), null, { redo: 0, helper: true });
  assert.ok(c.ok, c.errors);
  const whens = [...new Set(helperBranches(c))].sort();
  assert.deepStrictEqual(whens, ['redo from CaseFile by Intake', 'redo from Claim by Claimant', 'redo from Report by Lab', 'stop: the process cannot go on honestly'].sort());
  const v = await nuscr.check(c.source);
  assert.ok(v.ok, v.error);
});

test('the helper never goes back across an outcome', () => {
  const wf = { workflow_name: 'Pay', result: { from: 'Shop', to: 'Buyer' }, rules: [], outcomes: ['Payment', 'Shipped', 'Refund'], steps: [
    M('Buyer', 'Shop', 'Order'), M('Buyer', 'Shop', 'Payment'), M('Warehouse', 'Shop', 'StockNote'),
    { decision: { by: 'Shop', branches: [
      { when: 'ships', steps: [M('Shop', 'Buyer', 'Shipped')] },
      { when: 'refunds', steps: [M('Shop', 'Buyer', 'Refund')] }] } }] };
  const c = compile(wf, null, { redo: 0, helper: true });
  assert.ok(c.ok, c.errors);
  const whens = [...new Set(helperBranches(c))];
  assert.ok(whens.includes('redo from StockNote by Warehouse'));
  assert.ok(!whens.some((w) => /Order|Payment/.test(w)), whens.join('; '));
});

test('with redo, the helper is asked only after the redo rounds; within the line and path availability hold', { skip: !haveNuscr }, async () => {
  const wf = CLAIM();
  const outcomes = requiredOutcomes(wf).required.map((x) => x.label);
  const base = compile(wf, null, { honest: false });
  for (const opt of [{ redo: 0, helper: true }, { redo: 2, helper: true }]) {
    const c = compile(wf, null, opt);
    const v = await nuscr.check(c.source);
    assert.ok(v.ok, v.error);
    const cons = conservative.check(base, c, { final: 'Claimant', outcomes });
    assert.ok(cons.ok, JSON.stringify(cons.findings.slice(0, 2)));
    const a = availability.check({ efsms: v.efsms, notices: c.notices, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements },
      { workflow: wf, outcomes });
    assert.ok(!a.violations.some((x) => x.kind !== 'A1' || x.what === 'closed'), a.violations.slice(0, 3).map((x) => x.message).join('\n'));
  }
  const first = Object.values(compile(wf, null, { redo: 2, helper: true }).notices).find((n) => n.by === 'Assessor' && n.redo && n.redo.round === 1);
  assert.ok(first, 'the first honest move is still the redo that asks the Lab');
});

test('runtime: the Assessor cannot decide, the helper has the Lab redo its report, the claim is paid', { skip: !haveNuscr }, async () => {
  const c = compile(CLAIM(), null, { redo: 0, helper: true });
  const r = await nuscr.check(c.source);
  const s = engine.newSession({ id: 'h', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  const open = (role, pred) => engine.allowedSends(s, role).find((a) => c.notices[a.label] && pred(c.notices[a.label]));
  const backend = await createBackend({ backend: 'fake', replies: {
    Claimant: [JSON.stringify(act('Intake', 'Claim', 'water damage, 1200 EUR'))],
    Intake: [JSON.stringify(act('Assessor', 'CaseFile', 'claim 1200 EUR'))],
    Lab: [JSON.stringify(act('Assessor', 'Report', 'no moisture reading')), JSON.stringify(act('Assessor', 'Report', 'moisture 38%, consistent with a leak'))],
    Assessor: [
      () => { const o = open('Assessor', (n) => n.kind === 'not_decided'); return JSON.stringify(act(o.to, o.label, 'the report has no moisture reading')); },
      () => { const o = open('Assessor', (n) => n.when === 'approves'); return JSON.stringify([act(o.to, o.label, 'the reading supports the claim'), act('Payer', 'Approval', 'approved')]); },
    ],
    Helper: [() => { const o = open('Helper', (n) => n.when === 'redo from Report by Lab'); return JSON.stringify(act(o.to, o.label, 'the Lab must measure moisture')); }],
    Payer: [JSON.stringify(act('Claimant', 'Payment', 'paid 1200 EUR'))],
  } });
  const result = await runtime.run({ session: s, backend, briefs: {}, refereeSettings: null });
  assert.strictEqual(result.outcome, 'complete', JSON.stringify(result));
  const sent = s.log.filter((e) => e.kind === 'send' && !c.notices[e.label]).map((e) => e.label);
  assert.deepStrictEqual([...sent.slice(0, 3)].sort(), ['CaseFile', 'Claim', 'Report']);
  assert.deepStrictEqual(sent.slice(3), ['AskHelper', 'RedoFromReport', 'Report', 'Approval', 'Payment']);
  // the helper's reason reaches the Lab with the request
  assert.match(s.log.find((e) => e.kind === 'send' && e.label === 'RedoFromReport').payload, /measure moisture/);
  // and says what it is: a request to do the step again, not that the helper could not go on
  assert.match(s.log.find((e) => e.kind === 'send' && e.label === 'RedoFromReport').payload, /^Helper asks you to send Report again, because: /);
});

test('runtime: the helper sees from the ledger who was asked again, not only the asking role\'s account', { skip: !haveNuscr }, async () => {
  // the Lab works on a sample from the Intake, so its report is the Assessor's last input: the redo asks the Lab
  const wf = { workflow_name: 'Claim', result: { from: 'Payer', to: 'Claimant' }, rules: [], steps: [
    M('Claimant', 'Intake', 'Claim'), M('Intake', 'Assessor', 'CaseFile'), M('Intake', 'Lab', 'Sample'), M('Lab', 'Assessor', 'Report'),
    { decision: { by: 'Assessor', branches: [
      { when: 'approves', steps: [M('Assessor', 'Payer', 'Approval'), M('Payer', 'Claimant', 'Payment')] },
      { when: 'denies, with the reason', steps: [M('Assessor', 'Claimant', 'Denial')] }] } }] };
  const c = compile(wf, null, { redo: 1, helper: true });
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
  const s = engine.newSession({ id: 'h2', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  const open = (role, pred) => engine.allowedSends(s, role).find((a) => c.notices[a.label] && pred(c.notices[a.label]));
  const again = (role) => engine.allowedSends(s, role).find((a) => c.restatements[a.label]);
  let seen = '';
  const backend = await createBackend({ backend: 'fake', replies: {
    Claimant: [JSON.stringify(act('Intake', 'Claim', 'water damage, 1200 EUR'))],
    Intake: [JSON.stringify([act('Assessor', 'CaseFile', 'claim 1200 EUR'), act('Lab', 'Sample', 'plaster sample')])],
    Lab: [JSON.stringify(act('Assessor', 'Report', 'no moisture reading')),
      () => { const o = again('Lab'); return JSON.stringify(act(o.to, o.label, 'no moisture reading')); }],
    Assessor: [
      () => { const o = open('Assessor', (n) => n.redo); return JSON.stringify(act(o.to, o.label, 'I asked the Intake for the case file again')); },
      () => { const o = open('Assessor', (n) => n.asksHelper); return JSON.stringify(act(o.to, o.label, 'still no reading')); },
    ],
    Helper: [(prompt) => { seen = prompt; const o = open('Helper', (n) => n.stop); return JSON.stringify(act(o.to, o.label, 'stop')); }],
  } });
  await runtime.run({ session: s, backend, briefs: {}, refereeSettings: null });
  // the Assessor wrote that it asked the Intake; the ledger shows the Lab was asked, and the case file never was
  assert.match(seen, /What was asked again in this run \(the program's record, not a role's account\):/);
  assert.match(seen, /- Lab sent Report again once, at Assessor's request/);
  assert.match(seen, /- never asked again: .*CaseFile by Intake/);
  assert.doesNotMatch(seen, /never asked again: .*Report by Lab/);
});

test('the helper\'s re-run sends again only what follows from the redone step', { skip: !haveNuscr }, async () => {
  // the case file and the lab report are independent: redoing the case file does not ask the Lab again
  const c = compile(CLAIM(), null, { redo: 0, helper: true });
  const v = await nuscr.check(c.source);
  assert.ok(v.ok, v.error);
  const lines = c.source.split('\n');
  const at = lines.findIndex((l) => /RedoFromCaseFile\(content: String\) from Helper to Intake;/.test(l));
  assert.ok(at > 0, 'the helper may redo from the case file');
  assert.match(lines[at + 1], /CaseFile\(.*\) from Intake to Assessor;/);
  assert.match(lines[at + 2], /choice at Assessor/);
  const report = lines.findIndex((l) => /RedoFromReport\(content: String\) from Helper to Lab;/.test(l));
  assert.match(lines[report + 1], /Report\(.*\) from Lab to Assessor;/);
});
