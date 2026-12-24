'use strict';
// Input not accepted (returnInput): a role may send back any input of its next action (a message
// it received since it last sent one) to its sender, with the reason; the sender revises it, the role is asked
// again; the rounds are in the protocol, and an outcome is never sent back.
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
const REVIEW = () => ({ workflow_name: 'Review', result: { from: 'Reviewer', to: 'Author' }, rules: [], steps: [
  M('Author', 'Reviewer', 'Draft'), M('Lab', 'Reviewer', 'TestReport'),
  { decision: { by: 'Reviewer', branches: [
    { when: 'accepts', steps: [M('Reviewer', 'Author', 'Accepted')] },
    { when: 'rejects, with the reason', steps: [M('Reviewer', 'Author', 'Rejected')] }] } }] });

async function session(wf, options) {
  const c = compile(wf, null, options);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
  const s = engine.newSession({ id: 'i', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  return { c, s, r };
}
const firstRound = (c) => Object.entries(c.notices).filter(([, n]) => n.redo && n.redo.round === 1).map(([l, n]) => ({ l, ...n.redo }));

test('compile: the Reviewer may send back either input, the draft or the test report; without returnInput only the last', { skip: !haveNuscr }, async () => {
  const plain = firstRound(compile(REVIEW(), null, { redo: 2 }));
  assert.deepStrictEqual(plain.map((x) => x.label), ['TestReport']);
  const back = firstRound(compile(REVIEW(), null, { redo: 2, returnInput: true }));
  assert.deepStrictEqual(back.map((x) => `${x.from}:${x.label}`).sort(), ['Author:Draft', 'Lab:TestReport']);
  assert.ok(back.every((x) => x.input));
});

test('the completion is within the line (outcome mode) and path availability holds', { skip: !haveNuscr }, async () => {
  const wf = REVIEW();
  const outcomes = requiredOutcomes(wf).required.map((x) => x.label);
  const base = compile(wf, null, { honest: false });
  const { c, r } = await session(wf, { redo: 2, returnInput: true, autoNotYet: true, restateNotYet: true });
  const cons = conservative.check(base, c, { final: 'Author', outcomes });
  assert.ok(cons.ok, JSON.stringify(cons.findings.slice(0, 3)));
  const a = availability.check({ efsms: r.efsms, notices: c.notices, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements },
    { workflow: wf, outcomes });
  assert.ok(a.ok, a.violations.slice(0, 3).map((v) => v.message).join('\n'));
});

test('runtime: the Reviewer sends the draft back with the reason, the Author revises it, the Reviewer accepts', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(REVIEW(), { redo: 2, returnInput: true });
  const open = (pred) => engine.allowedSends(s, 'Reviewer').find((a) => c.notices[a.label] && pred(c.notices[a.label]));
  const backend = await createBackend({ backend: 'fake', replies: {
    Author: [JSON.stringify(act('Reviewer', 'Draft', 'draft v1')), JSON.stringify(act('Reviewer', 'DraftRevised', 'draft v2, with the missing method section'))],
    Lab: [JSON.stringify(act('Reviewer', 'TestReport', 'all tests pass'))],
    Reviewer: [
      () => { const o = open((n) => n.redo && n.redo.input && n.redo.label === 'Draft'); return JSON.stringify(act(o.to, o.label, 'the method section is missing')); },
      () => { const o = open((n) => n.when === 'accepts'); return JSON.stringify([act(o.to, o.label, 'now complete'), act('Author', 'Accepted', 'accepted')]); },
    ],
  } });
  const result = await runtime.run({ session: s, backend, briefs: {}, refereeSettings: null });
  assert.strictEqual(result.outcome, 'complete', JSON.stringify(result));
  const sends = s.log.filter((e) => e.kind === 'send' && !c.notices[e.label]);
  assert.deepStrictEqual(sends.map((e) => e.label), ['Draft', 'TestReport', 'InputNotAcceptedDraft', 'DraftRevised', 'Accepted']);
  // the reason reaches the Author with the message that sends the draft back
  assert.match(sends[2].payload, /method section is missing/);
});

test('an outcome is never sent back: a payment received is not an input that can be returned', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'Pay', result: { from: 'Shop', to: 'Buyer' }, rules: [], outcomes: ['Payment', 'Shipped', 'Refund'], steps: [
    M('Buyer', 'Shop', 'Payment'), M('Buyer', 'Shop', 'Address'),
    { decision: { by: 'Shop', branches: [
      { when: 'ships', steps: [M('Shop', 'Buyer', 'Shipped')] },
      { when: 'refunds', steps: [M('Shop', 'Buyer', 'Refund')] }] } }] };
  const back = firstRound(compile(wf, null, { redo: 2, returnInput: true }));
  assert.ok(!back.some((x) => x.label === 'Payment'));
});
