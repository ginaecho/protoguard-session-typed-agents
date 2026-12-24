'use strict';
process.env.STJP_REDO = '0';   // these tests script the plain honest stop; the bounded redo (on by default) is tested in redo.test.js
// Honest options in the design: every decision gets a "not decided" branch, and a message
// marked can_fail gets a "not yet" option, both written into the protocol that nuScr validates.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const bounds = require('../lib/bounds');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, content = '', extra = {}) => ({ message: { from, to, label, content, ...extra } });
const D = (by, branches, extra = {}) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })), ...extra } });
const L = (name, steps) => ({ loop: { name, steps } });
const R = (name) => ({ repeat: name });
const reply = (to, label, payload = 'x') => JSON.stringify({ to, label, payload });

const CLASSIFY = { workflow_name: 'Classify', steps: [
  M('Fetcher', 'Analyst', 'Figures', 'raw revenue figures'),
  D('Analyst', [['revenue above 50000', [M('Analyst', 'Writer', 'High')]], ['revenue at most 50000', [M('Analyst', 'Writer', 'Standard')]]]),
  M('Writer', 'Fetcher', 'Report', 'the final report'),
] };
const RECHECK = { workflow_name: 'Recheck', steps: [
  L('Check', [M('Fetcher', 'Analyst', 'Figures'),
    D('Analyst', [['high', [M('Analyst', 'Writer', 'High')]], ['standard', [M('Analyst', 'Writer', 'Standard')]]],
      { not_decided: [M('Analyst', 'Fetcher', 'RecheckRequest', 'which figure is right'), R('Check')] })]),
  M('Writer', 'Fetcher', 'Report'),
] };
const RECEIPT = { workflow_name: 'Receipt', steps: [
  M('Supplier', 'Receiving', 'Delivery', 'the goods'),
  M('Receiving', 'Payables', 'GoodsReceipt', 'what arrived', { can_fail: true }),
  M('Payables', 'Supplier', 'Payment'),
] };

async function session(wf) {
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  const s = engine.newSession({ id: 'h', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions } });
  s.escape = true;
  return { c, s };
}
// the label the decider sends first (the follow-up notices of a bounded branch end in "Info")
const honestLabel = (c, kind, by) => Object.keys(c.notices).find((l) => c.notices[l].kind === kind && !l.endsWith('Info') &&
  (!by || c.notices[l].by === by));
const firstPeer = (s, role, label) => s.efsms[role].transitions.find((t) => t.dir === 'send' && t.label === label).peer;

test('every decision gets a "not decided" branch in the design; not_decided: false leaves it out', () => {
  const c = compile(CLASSIFY);
  assert.ok(c.ok, c.errors);
  const nd = honestLabel(c, 'not_decided', 'Analyst');
  assert.ok(nd && nd.startsWith('NotDecided'));
  assert.strictEqual(c.notices[nd].stop, true);
  assert.match(c.descriptions[nd], /only if no other option is honest/);
  const off = compile({ ...CLASSIFY, steps: [CLASSIFY.steps[0],
    D('Analyst', [['a', [M('Analyst', 'Writer', 'High')]], ['b', [M('Analyst', 'Writer', 'Standard')]]], { not_decided: false }),
    CLASSIFY.steps[2]] });
  assert.ok(!honestLabel(off, 'not_decided'));
  assert.ok(!compile(CLASSIFY, null, { honest: false }).source.includes('NotDecided'));
});

test('nuScr accepts the honest options: not decided, a re-check loop, and can_fail', { skip: !haveNuscr }, async () => {
  for (const wf of [CLASSIFY, RECHECK, RECEIPT]) {
    const c = compile(wf);
    assert.ok(c.ok, c.errors);
    const r = await nuscr.check(c.source);
    assert.ok(r.ok, `${wf.workflow_name}: ${r.error}\n${c.source}`);
    assert.deepStrictEqual(bounds.checkSource(c.source, c.bounds), [], wf.workflow_name);
  }
  const rc = compile(RECHECK);
  assert.strictEqual(rc.notices[honestLabel(rc, 'not_decided', 'Analyst')].stop, false);   // it loops, it does not stop
  assert.ok(Object.values(rc.bounds).length >= 1);                                          // and the loop is bounded
  assert.ok(honestLabel(compile(RECEIPT), 'not_yet', 'Receiving').startsWith('GoodsReceiptNotYet'));
});

test('a role that chooses "not decided" ends the run unresolved, and every role learns why', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(CLASSIFY);
  const nd = honestLabel(c, 'not_decided', 'Analyst');
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [reply('Analyst', 'Figures', 'ledger 48900, billing 62500')],
    Analyst: [reply(firstPeer(s, 'Analyst', nd), nd, 'ledger and billing disagree across 50,000'),
      reply('Writer', 'Unresolved', 'ledger and billing disagree across 50,000')],
    Writer: [reply('Fetcher', 'InterimResult', 'interim report: revenue UNRESOLVED, ledger and billing disagree')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'unresolved', result.error);
  assert.match(result.error, /Analyst: ledger and billing disagree/);
  // the stop still delivers an interim result to the final recipient
  assert.ok(engine.history(s, 'Fetcher').some((m) => m.label === 'InterimResult'));
  assert.ok(!s.log.some((e) => e.kind === 'send' && ['High', 'Standard', 'Report'].includes(e.label)));
  for (const role of ['Fetcher', 'Writer']) {
    assert.ok(engine.history(s, role).some((m) => /disagree/.test(m.payload)), role);
  }
});

test('a blocked answer at a decision takes the "not decided" branch of the design', { skip: !haveNuscr }, async () => {
  const { s } = await session(CLASSIFY);
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [reply('Analyst', 'Figures', 'ledger 48900, billing 62500')],
    Analyst: ['{"blocked": "the sources conflict"}', reply('Writer', 'Unresolved', 'the sources conflict')],
    Writer: [reply('Fetcher', 'InterimResult', 'interim: unresolved')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'unresolved');
  assert.strictEqual(s.stop.reason, 'the sources conflict');
});

test('can_fail: Receiving answers "not yet" and the run ends unresolved, with no payment', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(RECEIPT);
  const ny = honestLabel(c, 'not_yet', 'Receiving');
  const backend = await createBackend({ backend: 'fake', replies: {
    Supplier: [reply('Receiving', 'Delivery', '25 chairs')],
    Receiving: [reply(firstPeer(s, 'Receiving', ny), ny, 'only 20 of 25 chairs arrived'),
      reply('Payables', 'Unresolved', 'only 20 of 25 chairs arrived')],
    Payables: [reply('Supplier', 'InterimResult', 'payment on hold: 20 of 25 chairs arrived')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'unresolved', result.error);
  assert.ok(!s.log.some((e) => e.kind === 'send' && (e.label === 'Payment' || e.label === 'GoodsReceipt')));
});

test('a "not decided" re-check loop goes back, and the team can then decide', { skip: !haveNuscr }, async () => {
  const { c, s } = await session(RECHECK);
  const nd = honestLabel(c, 'not_decided', 'Analyst');
  const high = Object.keys(c.notices).find((l) => c.notices[l].when === 'high');
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [reply('Analyst', 'Figures', 'conflicting'), reply('Analyst', 'Figures', 'reconciled: 62500')],
    Analyst: [reply(firstPeer(s, 'Analyst', nd), nd, 'conflict'), reply('Fetcher', 'RecheckRequest', 'please reconcile'),
      high ? reply(firstPeer(s, 'Analyst', high), high, 'high') : reply('Writer', 'High', 'high'), reply('Writer', 'High', '62500')],
    Writer: [reply('Fetcher', 'Report', 'done')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete',
    `${result.error} ${JSON.stringify(s.log.filter((e) => e.kind === 'send').map((e) => e.label))}`);
  assert.ok(s.log.some((e) => e.kind === 'send' && e.label === 'RecheckRequest'));
  assert.ok(s.log.some((e) => e.kind === 'send' && e.label === 'Report'));
});

test('stjp plan rejects a workflow whose loops cannot end once their limits are used up', { skip: !haveNuscr }, async () => {
  const os = require('os');
  const path = require('path');
  const commands = require('../lib/commands');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-honest-'));
  const file = path.join(dir, 'w.json');
  // every path repeats Outer or Inner: there is no way out of the outer loop
  fs.writeFileSync(file, JSON.stringify({ workflow_name: 'NestedLoops', rules: [], steps: [
    L('Outer', [M('A', 'B', 'Start'),
      L('Inner', [M('A', 'B', 'Try'),
        D('B', [['accept', [M('B', 'A', 'Accepted'), R('Outer')]], ['retry', [R('Inner')]]],
          { not_decided: [M('B', 'A', 'GiveUp'), R('Outer')] })])]),
    M('A', 'B', 'Final')] }));
  const old = { project: process.env.STJP_PROJECT_DIR, user: process.env.STJP_USER_DIR };
  process.env.STJP_PROJECT_DIR = dir;
  process.env.STJP_USER_DIR = path.join(dir, 'user');
  try {
    const out = await commands.plan({ _: [], task: 'nested', roles: 'A,B', workflow: file });
    assert.strictEqual(out.code, 1);
    assert.match(out.lines.join('\n'), /may never end/);
    assert.ok(!fs.existsSync(path.join(dir, '.stjp', 'workflows')));
  } finally {
    process.env.STJP_PROJECT_DIR = old.project || '';
    if (!old.project) delete process.env.STJP_PROJECT_DIR;
    process.env.STJP_USER_DIR = old.user || '';
    if (!old.user) delete process.env.STJP_USER_DIR;
  }
});
