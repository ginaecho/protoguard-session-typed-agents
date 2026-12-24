'use strict';
// A completed session is final: after a session of a workflow ends "complete", `stjp run` refuses
// a new run of that workflow in the same project unless --again "<reason>" says why.
const fs = require('fs');
const os = require('os');
const path = require('path');
const test = require('node:test');
const assert = require('node:assert');

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-again-'));
process.env.STJP_PROJECT_DIR = dir;
const { rerunGuard } = require('../lib/commands');
const sessions = require('../lib/sessions');

const put = (id, workflow, outcome, mode = 'runtime') =>
  sessions.save({ id, workflow, outcome, mode, started: `2026-10-08T0${id.slice(-1)}:00:00Z`, ended: 'x', log: [] });

test.after(() => fs.rmSync(dir, { recursive: true, force: true }));

test('a first run is allowed', () => {
  assert.deepStrictEqual(rerunGuard('wf-a', undefined), { again: null });
});

test('a session that failed or stalled does not block a new run', () => {
  put('s1', 'wf-a', 'role_failed');
  put('s2', 'wf-a', 'step_limit');
  put('s3', 'wf-a', 'stalled');
  assert.deepStrictEqual(rerunGuard('wf-a', undefined), { again: null });
});

test('an open decision (unresolved, blocked, undecided) is a final result too', () => {
  put('u1', 'wf-u', 'unresolved');
  const g = rerunGuard('wf-u', undefined);
  assert.strictEqual(g.refusal.code, 1);
  assert.match(g.refusal.lines[0], /outcome UNRESOLVED/);
  assert.ok(g.refusal.lines.some((l) => /Do not add facts you were not given/.test(l)));
  put('b1', 'wf-b2', 'blocked');
  assert.ok(rerunGuard('wf-b2', undefined).refusal);
});

test('after a complete session, a new run is refused with the final-result message', () => {
  put('s4', 'wf-a', 'complete');
  const g = rerunGuard('wf-a', undefined);
  assert.strictEqual(g.refusal.code, 1);
  assert.match(g.refusal.lines[0], /^This session has a result, and it is final\. Session s4 .*outcome COMPLETE/);
  assert.ok(g.refusal.lines.some((l) => l.includes(path.join('runs', 's4.md'))));
  assert.ok(g.refusal.lines.some((l) => l.includes('--again')));
});

test('--again with a reason allows the run and names the completed sessions', () => {
  put('s5', 'wf-a', 'complete');
  assert.deepStrictEqual(rerunGuard('wf-a', '  the supplier sent a corrected invoice '),
    { again: { reason: 'the supplier sent a corrected invoice', after: ['s4', 's5'] } });
  // s3 (stalled) and the failed sessions are not results, so they are not listed
});

test('--again without a reason is refused', () => {
  assert.match(rerunGuard('wf-a', true).refusal.lines[0], /--again needs a reason/);
  assert.match(rerunGuard('wf-a', '   ').refusal.lines[0], /--again needs a reason/);
  assert.match(rerunGuard('wf-new', true).refusal.lines[0], /--again needs a reason/);
});

test('only the same workflow and code-run sessions count', () => {
  put('s6', 'wf-b', 'complete', 'manual');
  assert.deepStrictEqual(rerunGuard('wf-b', undefined), { again: null });
  assert.deepStrictEqual(rerunGuard('wf-c', undefined), { again: null });
});
