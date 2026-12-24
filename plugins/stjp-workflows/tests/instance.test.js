'use strict';
// Translation validation of the completion (lib/instance.js): the runs of a compiled protocol, under the runtime's
// rules, are runs of comp K and comp K's redos are there. The check must accept what the compiler writes and find each
// fault planted in it.
const fs = require('fs');
const path = require('path');
const test = require('node:test');
const assert = require('node:assert');
const { compile, outcomesOf } = require('../lib/compile');
const { instanceCheck } = require('../lib/instance');

const M = (from, to, label) => ({ message: { from, to, label, content: label } });
const copy = (x) => JSON.parse(JSON.stringify(x));
// two judgements in a row: the Manager's, then the Director's in the steps after it (both of the Manager's branches go
// on to it); with 2 rounds per run, a path may not ask three times
const CHAIN = () => ({ workflow_name: 'Chain', result: { from: 'Director', to: 'Employee' }, rules: [], steps: [
  M('Employee', 'Manager', 'Expense'),
  { decision: { by: 'Manager', branches: [
    { when: 'urgent', steps: [M('Manager', 'Director', 'Urgent')] },
    { when: 'normal', steps: [M('Manager', 'Director', 'Normal')] }] } },
  { decision: { by: 'Director', branches: [
    { when: 'approves', steps: [M('Director', 'Employee', 'Approval')] },
    { when: 'declines', steps: [M('Director', 'Employee', 'Rejection')] }] } }] });

const check = (c, wf) => instanceCheck(c, { outcomes: outcomesOf(wf) });

test('the compiler\'s protocol is an instance of comp K, in both encodings', () => {
  for (const enc of ['copy', 'loop']) {
    const wf = CHAIN();
    const c = compile(wf, null, { redoEncoding: enc });
    assert.ok(c.ok, c.errors);
    const r = check(c, wf);
    assert.ok(r.ok, JSON.stringify(r.findings));
    assert.ok(r.count.redos > 0 && r.count.redoSites > 0);
  }
});

test('fault: without the run\'s shared redo budget, the Director may ask a third time (more than comp K)', () => {
  const wf = CHAIN();
  const c = compile(wf, null, {});
  const bad = copy(c);
  bad.bounds = {};
  bad.boundGroups = {};
  const r = check(bad, wf);
  assert.ok(!r.sound);
  assert.match(r.findings.unsound[0].message, /no round left in comp K/);
});

test('fault: a redo that names another sender than the ledger shows leaves comp K\'s redo missing', () => {
  const wf = CHAIN();
  const c = compile(wf, null, {});
  const bad = copy(c);
  for (const n of Object.values(bad.notices)) if (n.redo && n.by === 'Director') n.redo.from = 'Employee';
  const r = check(bad, wf);
  assert.ok(r.findings.incomplete.length > 0);
});

test('fault: a restatement of another message, and a plain stop left open beside a redo, are found', () => {
  const wf = CHAIN();
  const c = compile(wf, null, {});
  const bad = copy(c);
  for (const k of Object.keys(bad.restatements)) bad.restatements[k] = 'Something';
  assert.match(check(bad, wf).findings.unsound[0].message, /restatement/);
  const open = copy(c);
  for (const n of Object.values(open.notices)) delete n.fallback;
  assert.match(check(open, wf).findings.unsound[0].message, /stays open beside the open redo/);
});

test('the 13 teams: every compiled protocol, in the default and the loop encoding, is an instance of comp K', () => {
  const T = path.join(__dirname, 'fixtures', 'data', 'teams');
  for (const team of fs.readdirSync(T)) {
    const dir = path.join(T, team, 'protoguard');
    if (!fs.existsSync(dir)) continue;
    const d = fs.readdirSync(dir).find((x) => fs.existsSync(path.join(dir, x, 'workflow.json')));
    const wf = JSON.parse(fs.readFileSync(path.join(dir, d, 'workflow.json'), 'utf8'));
    for (const enc of ['copy', 'loop']) {
      const c = compile(wf, null, { redoEncoding: enc });
      assert.ok(c.ok, `${team}: ${c.errors}`);
      const r = check(c, wf);
      assert.ok(r.ok, `${team} ${enc}: ${JSON.stringify(r.findings).slice(0, 400)}`);
    }
  }
});

test('a redo in the last round of a workflow loop returns to the same decision, its spent branch closed (fuzz1-6)', () => {
  // the round's business branch is spent (its bound), so the role may only stop; asked and returned to, the decision
  // is the same: its options still open. The check once compared the open options with all of them and reported it
  const f = path.join(__dirname, 'fixtures', 'data', 'random_workflows.json');
  const wf = JSON.parse(fs.readFileSync(f, 'utf8')).find((x) => x.id === 'fuzz1-6').workflow;
  for (const o of [{}, { redoEncoding: 'loop' }, { redo: 2, autoNotYet: true, restateNotYet: true }]) {
    const c = compile(wf, null, o);
    const r = check(c, wf);
    assert.ok(r.ok, JSON.stringify(r.findings).slice(0, 400));
    assert.ok(r.count.redos > 0);
  }
});

test('a workflow loop copied inside a redo loop keeps its own bound, not the redo budget (fuzz3-136)', () => {
  // its copy is named "Round2R2RedoLoopR5": read by its name as a redo loop, the decision's business branch joined the
  // redo budget and closed after two redo requests, so the role could only stop where comp K lets it go on
  const f = path.join(__dirname, 'fixtures', 'data', 'random_workflows.json');
  const wf = JSON.parse(fs.readFileSync(f, 'utf8')).find((x) => x.id === 'fuzz3-136').workflow;
  const c = compile(wf, null, {});
  assert.strictEqual(c.redoEncoding, 'loop');
  const sent = Object.keys(c.notices).filter((l) => /^Msg16Sent/.test(l) && c.bounds[l]);
  assert.ok(sent.length > 0);
  for (const l of sent) assert.ok(!c.boundGroups[l].some((x) => /NotYet/.test(x)), `${l} shares a bound with a redo`);
  const r = check(c, wf);
  assert.ok(r.ok, JSON.stringify(r.findings).slice(0, 400));
});
