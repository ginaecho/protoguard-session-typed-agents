'use strict';
// The intent's rules, checked on every path of the workflow, and the interim result that a
// stop still delivers. The nuScr test skips when nuScr is not installed.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile, resultOf } = require('../lib/compile');
const nuscr = require('../lib/nuscr');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: '', ...extra } });
const D = (by, branches, extra = {}) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })), ...extra } });
const L = (name, steps) => ({ loop: { name, steps } });
const R = (name) => ({ repeat: name });

// Procurement may treat a quote as clear and skip clarification: a "must clarify" rule fails
const OPTIONAL = { workflow_name: 'Quotes', steps: [
  M('Procurement', 'Supplier', 'RequestQuote'),
  M('Supplier', 'Procurement', 'Quote'),
  D('Procurement', [['quote is clear', []], ['quote is unclear', [M('Procurement', 'Supplier', 'Clarify'), M('Supplier', 'Procurement', 'RevisedQuote')]]]),
  M('Procurement', 'Supplier', 'PurchaseOrder'),
  M('Supplier', 'Procurement', 'Delivery'),
] };
// the same with a mandatory confirmation round
const REQUIRED = { workflow_name: 'Quotes', steps: [
  M('Procurement', 'Supplier', 'RequestQuote'),
  M('Supplier', 'Procurement', 'Quote'),
  M('Procurement', 'Supplier', 'ConfirmFinalQuote'),
  M('Supplier', 'Procurement', 'FinalQuote'),
  M('Procurement', 'Supplier', 'PurchaseOrder'),
  M('Supplier', 'Procurement', 'Delivery'),
] };
const CLASSIFY = { workflow_name: 'Classify', steps: [
  M('Fetcher', 'Analyst', 'Figures'),
  D('Analyst', [['high', [M('Analyst', 'Auditor', 'AuditRequest'), M('Auditor', 'Analyst', 'AuditFindings'), M('Analyst', 'Writer', 'High')]],
    ['standard', [M('Analyst', 'Writer', 'Standard')]]]),
  M('Writer', 'Fetcher', 'Report'),
] };
const rulesOf = (wf, rules) => compile({ ...wf, rules }, null, { requireRules: true });

test('a "must" rule passes when its step is on every path, and fails when a branch can skip it', () => {
  const rule = (by) => ({ rule: 'obtain a clarified final quote before award', enforced_by: [by] });
  const bad = rulesOf(OPTIONAL, [rule('RevisedQuote')]);
  assert.strictEqual(bad.ok, false);
  assert.match(bad.errors.join(), /not enforced: a path completes without RevisedQuote/);
  assert.match(bad.errors.join(), /Example path: RequestQuote > Quote > /);
  assert.ok(rulesOf(REQUIRED, [rule('FinalQuote')]).ok, rulesOf(REQUIRED, [rule('FinalQuote')]).errors);
});

test('scoped rules: "after" applies only on paths that send the trigger; "before" checks order', () => {
  const audit = { rule: 'high revenue must be audited', after: 'AuditRequest', enforced_by: ['AuditFindings'] };
  assert.ok(rulesOf(CLASSIFY, [audit]).ok);                                        // the standard path is not affected
  const order = { rule: 'audit before the high classification goes out', enforced_by: ['AuditFindings'], before: 'High' };
  assert.ok(rulesOf(CLASSIFY, [order]).ok);
  const wrong = { rule: 'the report needs an audit first', enforced_by: ['AuditFindings'], before: 'Report' };
  assert.match(rulesOf(CLASSIFY, [wrong]).errors.join(), /Report can be sent before AuditFindings/);
});

test('paths that end through an honest stop are exempt; unknown labels and a missing rules list are reported', () => {
  // every decision has a "not decided" stop; it must not count as skipping the rule
  assert.ok(rulesOf(REQUIRED, [{ rule: 'deliver', enforced_by: ['Delivery'] }]).ok);
  assert.match(rulesOf(REQUIRED, [{ rule: 'x', enforced_by: ['Nope'] }]).errors.join(), /Nope is not a message/);
  assert.match(rulesOf(REQUIRED, [{ rule: 'x' }]).errors.join(), /enforced_by/);
  const none = compile(REQUIRED, null, { requireRules: true });
  assert.strictEqual(none.ok, false);
  assert.match(none.errors.join(), /list every "must" of the intent in "rules"/);
  assert.ok(compile(REQUIRED).ok);                                                 // not required by default
});

test('a stop branch delivers an interim result from the final producer to the final recipient', () => {
  assert.deepStrictEqual(resultOf(CLASSIFY), { from: 'Writer', to: 'Fetcher' });
  assert.deepStrictEqual(resultOf({ ...CLASSIFY, result: { from: 'Analyst', to: 'Fetcher' } }), { from: 'Analyst', to: 'Fetcher' });
  const c = compile(CLASSIFY);
  assert.match(c.source, /Unresolved\(content: String\) from Analyst to Writer;\s*InterimResult\(content: String\) from Writer to Fetcher;/);
  // a stop inside a loop also delivers it, then ends
  const loop = compile({ workflow_name: 'Recheck', steps: [L('Check', [M('Fetcher', 'Analyst', 'Figures'),
    D('Analyst', [['ok', [M('Analyst', 'Writer', 'Result')]], ['again', [M('Analyst', 'Fetcher', 'Recheck'), R('Check')]]])]),
  M('Writer', 'Fetcher', 'Report')] });
  assert.ok(loop.ok, loop.errors);
  assert.match(loop.source, /InterimResult/);
});

test('nuScr accepts workflows with rules and interim results', { skip: !haveNuscr }, async () => {
  for (const wf of [REQUIRED, CLASSIFY]) {
    const c = compile(wf);
    const r = await nuscr.check(c.source);
    assert.ok(r.ok, `${wf.workflow_name}: ${r.error}\n${c.source}`);
  }
});

test('stjp plan --workflow requires the rules list; stjp check --workflow only validates', { skip: !haveNuscr }, async () => {
  const os = require('os');
  const path = require('path');
  const commands = require('../lib/commands');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-rules-'));
  const file = path.join(dir, 'w.json');
  fs.writeFileSync(file, JSON.stringify(REQUIRED));                                // no "rules" key
  const old = { project: process.env.STJP_PROJECT_DIR, user: process.env.STJP_USER_DIR };
  process.env.STJP_PROJECT_DIR = dir;
  process.env.STJP_USER_DIR = path.join(dir, 'user');
  try {
    const checked = await commands.check({ _: [], workflow: file });
    assert.strictEqual(checked.code, 0, checked.lines.join('\n'));
    const planned = await commands.plan({ _: [], task: 'quotes', roles: 'Procurement,Supplier', workflow: file });
    assert.strictEqual(planned.code, 1);
    assert.match(planned.lines.join('\n'), /list every "must" of the intent in "rules"/);
  } finally {
    for (const [k, v] of [['STJP_PROJECT_DIR', old.project], ['STJP_USER_DIR', old.user]]) {
      if (v === undefined) delete process.env[k]; else process.env[k] = v;
    }
  }
});

test('a store hit tells the host to run the stored workflow, not to compile again', { skip: !haveNuscr }, async () => {
  const os = require('os');
  const path = require('path');
  const commands = require('../lib/commands');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-hit-'));
  const file = path.join(dir, 'w.json');
  fs.writeFileSync(file, JSON.stringify({ ...REQUIRED, rules: [] }));
  const old = { project: process.env.STJP_PROJECT_DIR, user: process.env.STJP_USER_DIR };
  process.env.STJP_PROJECT_DIR = dir;
  process.env.STJP_USER_DIR = path.join(dir, 'user');
  try {
    const args = { _: [], task: 'quotes', roles: 'Procurement,Supplier', workflow: file };
    assert.match((await commands.plan(args)).lines.join('\n'), /ACCEPTED by the ProtoGuard checker and cached/);
    const hit = (await commands.plan(args)).lines.join('\n');
    assert.match(hit, /CACHE HIT/);
    assert.match(hit, /do not compile it again/);
    assert.ok(!/--replace/.test(hit));
  } finally {
    for (const [k, v] of [['STJP_PROJECT_DIR', old.project], ['STJP_USER_DIR', old.user]]) {
      if (v === undefined) delete process.env[k]; else process.env[k] = v;
    }
  }
});
