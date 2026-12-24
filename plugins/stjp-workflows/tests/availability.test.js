'use strict';
// Path availability (lib/availability.js): at every state where a role
// must act, it has an honest move, and that move is not a dead end. The checker is tested on compiled protocols and
// on deliberate faults, each of which it must report.
delete process.env.STJP_REDO;
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const nuscr = require('../lib/nuscr');
const availability = require('../lib/availability');
const { requiredOutcomes } = require('../lib/extend');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: label, ...extra } });

// the Clerk's decision is reached through two paths with two different last senders
const TWO_FEEDERS = () => ({ workflow_name: 'Forms', result: { from: 'Clerk', to: 'Starter' }, rules: [], steps: [
  M('Starter', 'Clerk', 'Case'),
  { decision: { by: 'Starter', branches: [
    { when: 'route A', steps: [M('Starter', 'Alice', 'GoA'), M('Alice', 'Clerk', 'FormA')] },
    { when: 'route B', steps: [M('Starter', 'Bob', 'GoB'), M('Bob', 'Clerk', 'FormB')] }] } },
  { decision: { by: 'Clerk', branches: [
    { when: 'accepts', steps: [M('Clerk', 'Starter', 'Accepted')] },
    { when: 'refuses, with the reason', steps: [M('Clerk', 'Starter', 'Refused')] }] } }] });

async function analyse(wf, options) {
  const c = compile(wf, null, options);
  assert.ok(c.ok, (c.errors || []).join('\n'));
  const v = await nuscr.check(c.source);
  assert.ok(v.ok, v.error);
  return { c, analysis: { efsms: v.efsms, notices: c.notices, relays: c.relays, stopMarks: c.stopMarks, restatements: c.restatements } };
}
const outcomesOf = (wf) => requiredOutcomes(wf).required.map((r) => r.label);
const kinds = (r) => r.violations.map((v) => `${v.kind}${v.what ? `:${v.what}` : ''}`);
const clone = (x) => JSON.parse(JSON.stringify(x));

test('the plain honest stop is a dead end where a feeder exists: A2 at the Clerk, for each of its two feeders', { skip: !haveNuscr }, async () => {
  const wf = TWO_FEEDERS();
  const { analysis } = await analyse(wf, { redo: 0 });
  const r = availability.check(analysis, { workflow: wf, outcomes: outcomesOf(wf) });
  const a2 = r.violations.filter((v) => v.kind === 'A2');
  assert.deepStrictEqual(a2.map((v) => v.last.label).sort(), ['FormA', 'FormB']);
  assert.ok(a2.every((v) => v.role === 'Clerk'));
});

test('the bounded redo removes the dead end: no A2, every redo asks the sender the ledger shows', { skip: !haveNuscr }, async () => {
  const wf = TWO_FEEDERS();
  const { analysis } = await analyse(wf, { redo: 2 });
  const r = availability.check(analysis, { workflow: wf, outcomes: outcomesOf(wf) });
  assert.ok(!kinds(r).some((k) => k.startsWith('A2') || k.startsWith('A3')), kinds(r).join(', '));
  assert.ok(r.redo > 0);
  // what the defaults leave: plain messages and restatements without an honest move (A1), reported, not hidden
  assert.ok(kinds(r).includes('A1:message') && kinds(r).includes('A1:restatement'));
});

test('every action: autoNotYet and restateNotYet give every role turn an honest move; path availability holds', { skip: !haveNuscr }, async () => {
  const wf = TWO_FEEDERS();
  const { analysis } = await analyse(wf, { redo: 2, autoNotYet: true, restateNotYet: true });
  const r = availability.check(analysis, { workflow: wf, outcomes: outcomesOf(wf) });
  assert.ok(r.ok, r.violations.slice(0, 3).map((v) => v.message).join('\n'));
  assert.ok(r.plainStop.restating > 0, 'the feeder asked to restate may say it cannot yet');
});

test('fault: a redo that asks the wrong role is reported (A2)', { skip: !haveNuscr }, async () => {
  const wf = TWO_FEEDERS();
  const { analysis } = await analyse(wf, { redo: 2 });
  const bad = clone(analysis);
  for (const n of Object.values(bad.notices)) if (n.redo && n.redo.from === 'Alice') n.redo.from = 'Bob';
  const r = availability.check(bad, { workflow: wf, outcomes: outcomesOf(wf) });
  assert.ok(r.violations.some((v) => v.kind === 'A2' && v.last && v.last.from === 'Alice'));
});

test('fault: a role turn with its honest move removed is reported (A1)', { skip: !haveNuscr }, async () => {
  const wf = TWO_FEEDERS();
  const { analysis } = await analyse(wf, { redo: 2, autoNotYet: true, restateNotYet: true });
  const bad = clone(analysis);
  const honest = (l) => bad.notices[l] && bad.notices[l].kind;
  const E = bad.efsms.Clerk;
  const q = E.transitions.find((t) => t.dir === 'send' && honest(t.label)).src;
  E.transitions = E.transitions.filter((t) => !(t.src === q && honest(t.label)));
  const r = availability.check(bad, { workflow: wf, outcomes: outcomesOf(wf) });
  assert.ok(r.violations.some((v) => v.kind === 'A1' && v.role === 'Clerk' && v.state === q));
});

test('fault: a redo whose restatement never comes back is reported (A2)', { skip: !haveNuscr }, async () => {
  const wf = TWO_FEEDERS();
  const { analysis } = await analyse(wf, { redo: 2 });
  const bad = clone(analysis);
  bad.restatements = {};                        // the restated messages are not recognised as the feeder's answer
  const r = availability.check(bad, { workflow: wf, outcomes: outcomesOf(wf) });
  assert.ok(r.violations.some((v) => v.kind === 'A2' && /without receiving/.test(v.message)));
});

test('fault: a redo path with a cycle is reported (A3)', { skip: !haveNuscr }, async () => {
  const wf = TWO_FEEDERS();
  const { analysis } = await analyse(wf, { redo: 2 });
  const bad = clone(analysis);
  const E = bad.efsms.Clerk;
  const redoLabel = Object.keys(bad.notices).find((l) => bad.notices[l].redo);
  const t = E.transitions.find((u) => u.label === redoLabel);
  // after the redo move, the Clerk's next transition leads back to the state it came from
  const next = E.transitions.find((u) => u.src === t.dst);
  next.dst = t.dst;
  const r = availability.check(bad, { workflow: wf, outcomes: outcomesOf(wf) });
  assert.ok(r.violations.some((v) => v.kind === 'A3'));
});

test('an outcome is never asked again: a decision fed by an outcome keeps the plain stop, counted as such', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'Pay', result: { from: 'Bank', to: 'Buyer' }, rules: [], outcomes: ['Payment', 'Receipt', 'Refund'], steps: [
    M('Buyer', 'Bank', 'Payment'),
    { decision: { by: 'Bank', branches: [
      { when: 'confirms', steps: [M('Bank', 'Buyer', 'Receipt')] },
      { when: 'returns it', steps: [M('Bank', 'Buyer', 'Refund')] }] } }] };
  const { analysis } = await analyse(wf, { redo: 2 });
  const r = availability.check(analysis, { workflow: wf, outcomes: wf.outcomes });
  assert.ok(r.plainStop.outcome_feeder > 0);
  assert.ok(!kinds(r).some((k) => k.startsWith('A2')));
});

test('a judgement reached with a feeder on one path and nothing on another: redo on the first, the plain stop kept as the fallback', { skip: !haveNuscr }, async () => {
  const engine = require('../lib/engine');
  const runtime = require('../lib/runtime');
  const wf = { workflow_name: 'Mixed', result: { from: 'Judge', to: 'Starter' }, rules: [], steps: [
    { decision: { by: 'Starter', branches: [
      { when: 'with a file', steps: [M('Starter', 'Judge', 'File')] },
      { when: 'without', steps: [M('Starter', 'Clerk', 'Note'), M('Clerk', 'Starter', 'Ack')] }] } },
    { decision: { by: 'Judge', branches: [
      { when: 'grants', steps: [M('Judge', 'Starter', 'Granted')] },
      { when: 'refuses, with the reason', steps: [M('Judge', 'Starter', 'Refused')] }] } }] };
  const { c, analysis } = await analyse(wf, { redo: 2 });
  const judge = Object.values(c.notices).filter((n) => n.by === 'Judge');
  assert.ok(judge.some((n) => n.redo && n.redo.label === 'File'), 'a redo asks the Starter for the file');
  assert.ok(judge.some((n) => n.fallback && n.kind === 'not_decided'), 'the plain stop stays for the path without a file');
  const r = availability.check(analysis, { workflow: wf, outcomes: outcomesOf(wf) });
  assert.ok(!r.violations.some((v) => v.kind === 'A2' || v.what === 'closed'), r.violations.map((v) => v.message).join('\n'));
  // the runtime: after the file, the fallback is closed (ask again first)
  const s = engine.newSession({ id: 'm', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { ...analysis, roles: Object.keys(analysis.efsms), projections: {}, protocol: 'Mixed', bounds: c.bounds, descriptions: c.descriptions, facts: c.facts, checks: c.checks, conditions: c.conditions } });
  const notice = (by, when) => Object.keys(c.notices).find((l) => c.notices[l].by === by && c.notices[l].when === when &&
    s.efsms[by].transitions.some((t) => t.label === l && t.src === s.states[by]));
  const send = (from, label) => { const a = engine.allowedSends(s, from).find((x) => x.label === label); assert.ok(a, `${label} allowed`); return engine.send(s, from, a.to, label, 'x'); };
  send('Starter', notice('Starter', 'with a file'));
  while (engine.allowedSends(s, 'Starter').some((a) => c.notices[a.label])) { const a = engine.allowedSends(s, 'Starter')[0]; engine.send(s, 'Starter', a.to, a.label, 'x'); }
  send('Starter', 'File');
  const fallback = engine.allowedSends(s, 'Judge').map((a) => a.label).find((l) => c.notices[l] && c.notices[l].fallback);
  assert.ok(fallback, 'the protocol allows the fallback here');
  const closed = await runtime.closedFor({ session: s, referee: null, conflicts: new Map(), briefs: {} }, 'Judge');
  assert.ok(closed.has(fallback), 'the runtime closes it: a redo fits the ledger');
  const redo = engine.allowedSends(s, 'Judge').map((a) => a.label).find((l) => c.notices[l] && c.notices[l].redo);
  assert.ok(redo && !closed.has(redo), 'the redo that asks the Starter for the file is open');
});
