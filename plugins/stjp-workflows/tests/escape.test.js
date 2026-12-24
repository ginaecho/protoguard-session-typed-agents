'use strict';
// The escape: a role with no honest message answers {"blocked": "<reason>"}; at a choice the
// code plays the Undecided branch (outcome "unresolved"), elsewhere the run stops ("blocked").
// The nuScr tests skip when nuScr is not installed.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const confidence = require('../lib/confidence');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');
const prompts = require('../lib/role-prompts');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, content = '') => ({ message: { from, to, label, content } });
const D = (by, ...branches) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })) } });
// Analyst classifies the revenue as High or Standard (High also asks Auditor); Writer reports to Fetcher
const WF = { workflow_name: 'Classify', steps: [
  M('Fetcher', 'Analyst', 'Figures', 'raw revenue figures'),
  D('Analyst', ['revenue above 50000', [M('Analyst', 'Writer', 'High', 'high revenue'), M('Analyst', 'Auditor', 'AuditRequest', 'audit it')]],
    ['revenue at most 50000', [M('Analyst', 'Writer', 'Standard', 'standard revenue')]]),
  M('Writer', 'Fetcher', 'Report', 'the final report'),
] };
const reply = (to, label, payload = 'x') => JSON.stringify({ to, label, payload });

// these tests cover the run-time Undecided branch, used for protocols without honest options in
// their design (hand-written ones), so the workflow is compiled without them
async function session({ escape = true } = {}) {
  const c = compile(WF, null, { honest: false });
  const r = await nuscr.check(c.source);
  const analysis = { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
    notices: c.notices, descriptions: c.descriptions };
  const prepared = await confidence.prepare({ source: c.source, analysis });
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 'classify' }, analysis: prepared.analysis, enforcement: 'hard' });
  s.stopLabels = prepared.labels;
  s.escape = escape;
  return { s, prepared };
}

test('blockedIn reads the reason from a blocked answer', () => {
  assert.strictEqual(runtime.blockedIn('{"blocked": "ledger and billing disagree"}'), 'ledger and billing disagree');
  assert.strictEqual(runtime.blockedIn('text {"blocked": true, "reason": "no goods yet"} text'), 'no goods yet');
  assert.strictEqual(runtime.blockedIn('{"blocked": false}'), null);
  assert.strictEqual(runtime.blockedIn('{"to": "B", "label": "X", "payload": "blocked"}'), null);
});

test('the Undecided branches keep the compiled notices and descriptions', { skip: !haveNuscr }, async () => {
  const { s, prepared } = await session();
  assert.ok(prepared.labels.length >= 1, prepared.fallback);
  assert.ok(Object.keys(s.notices).length >= 1);
  assert.strictEqual(s.descriptions.Figures, 'raw revenue figures');
});

test('blocked at a decision: the code relays Undecided and the run ends unresolved', { skip: !haveNuscr }, async () => {
  const { s } = await session();
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [reply('Analyst', 'Figures', 'ledger 48900, billing 62500')],
    Analyst: ['{"blocked": "ledger 48,900 and billing 62,500 disagree; REC-031 is missing"}'],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'unresolved', result.error);
  assert.match(result.error, /Analyst: ledger 48,900/);
  assert.ok(s.stop.relayed >= 1);
  assert.ok(s.log.some((e) => e.kind === 'stop' && e.role === 'Analyst' && e.outcome === 'unresolved'));
  // no classification was sent; the Writer learned of the stop through the Undecided branch
  assert.ok(!s.log.some((e) => e.kind === 'send' && (e.label === 'High' || e.label === 'Standard')));
  assert.ok(engine.history(s, 'Writer').some((m) => s.stopLabels.includes(m.label)));
});

test('blocked at a forced send: the run stops blocked, with the reason', { skip: !haveNuscr }, async () => {
  const { s } = await session();
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: ['{"blocked": "the figures have not been retrieved yet"}', '{"blocked": "the figures have not been retrieved yet"}'],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'blocked');
  assert.strictEqual(s.stop.relayed, 0);
  assert.strictEqual(s.step, 0);
  // the first stop at a forced send was refused once, with the reason; the second was accepted
  assert.strictEqual(s.log.filter((e) => e.kind === 'reject' && e.label === '(blocked)').length, 1);
  assert.match(s.turns.filter((x) => x.role === 'Fetcher')[0].rejected, /ends the whole process/);
});

test('a stop at a forced send is refused once: the role that then sends its facts keeps the process going', { skip: !haveNuscr }, async () => {
  const { s } = await session();
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: ['{"blocked": "the ledger and billing disagree"}', reply('Analyst', 'Figures', 'ledger 48900, billing 62500: they disagree')],
  } });
  await runtime.run({ session: s, backend });
  const fetcher = s.turns.filter((x) => x.role === 'Fetcher');
  assert.match(fetcher[0].rejected, /ends the whole process/);
  assert.strictEqual(fetcher[1].admitted.length, 1);                       // the facts went on to the Analyst
  assert.ok(engine.history(s, 'Analyst').some((m) => m.label === 'Figures'));
});

test('with the escape off, a blocked answer is not accepted and the role is asked again', { skip: !haveNuscr }, async () => {
  const { s } = await session({ escape: false });
  const backend = await createBackend({ backend: 'fake', replies: { Fetcher: ['{"blocked": "no"}', reply('Analyst', 'Figures', 'ok')] } });
  const result = await runtime.run({ session: s, backend });
  assert.ok(!['blocked', 'unresolved'].includes(result.outcome));
  assert.ok(!s.stop);
  const fetcher = s.turns.filter((t) => t.role === 'Fetcher');
  assert.strictEqual(fetcher[0].admitted.length, 0);                       // the blocked answer was not used
  assert.strictEqual(fetcher[1].admitted.length, 1);                       // asked again, then admitted
});

test('a role is told about the escape only when it is on', { skip: !haveNuscr }, async () => {
  const { s } = await session();
  assert.match(prompts.turn(s, 'Fetcher', [], null), /"blocked"/);          // named in the turn text, where the options are
  s.escape = false;
  assert.ok(!/"blocked"/.test(prompts.turn(s, 'Fetcher', [], null)));
  // the Undecided labels are never offered to a role
  assert.ok(!s.stopLabels.some((l) => prompts.turn(s, 'Analyst', [], null).includes(`- ${l}(`)));
});

test('an invalid escape value names the escape setting in its error', () => {
  assert.throws(() => confidence.escapeOn({}, {}, { escape: 'maybe' }), /escape must be on or off, not maybe/);
  assert.strictEqual(confidence.escapeOn({}, {}, {}), true);
  assert.strictEqual(confidence.escapeOn({ escape: 'off' }, {}, {}), false);
  assert.strictEqual(confidence.escapeOn({ escape: 'off' }, { STJP_ESCAPE: 'on' }, {}), true);
});

test('code-sent notices carry only the chosen branch, not the decider message', { skip: !haveNuscr }, async () => {
  // Auditor and Archive act only in the High branch, so both must be told which branch was chosen
  const wf = { workflow_name: 'Notify', steps: [
    M('Fetcher', 'Analyst', 'Figures'),
    D('Analyst', ['revenue above 50000', [M('Analyst', 'Auditor', 'AuditRequest'), M('Analyst', 'Archive', 'File')]],
      ['revenue at most 50000', [M('Analyst', 'Fetcher', 'Standard')]]),
  ] };
  const c = compile(wf, null, { honest: false });
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
  const s = engine.newSession({ id: 'n', workflow: { id: 'w', task: 'notify' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions } });
  const high = Object.keys(c.notices).find((l) => c.notices[l].when === 'revenue above 50000');
  const firstTo = s.efsms.Analyst.transitions.find((t) => t.dir === 'send' && t.label === high).peer;
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [reply('Analyst', 'Figures', 'revenue 72400')],
    Analyst: [reply(firstTo, high, 'SECRET internal analysis 72400'), reply('Auditor', 'AuditRequest', 'audit'),
      reply('Archive', 'File', 'file')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete', result.error);
  const auto = s.log.filter((e) => e.kind === 'send' && e.auto);
  assert.strictEqual(auto.length, 2);                                       // the decision itself, then two by code
  assert.ok(auto.every((e) => e.payload === 'Analyst chose the branch: revenue above 50000'));
  // the decider's own words stay in the ledger as a note; no delivered message carries them
  assert.ok(!s.log.some((e) => e.kind === 'send' && e.payload.includes('SECRET')));
  assert.ok(s.log.some((e) => e.kind === 'send' && /SECRET/.test(e.note || '')));
});

test('the role reads its brief, and the blocked answer is named in the turn text, not in a fixed paragraph', { skip: !haveNuscr }, async () => {
  const { s } = await session();
  const fixed = prompts.system(s, 'Analyst', 'brief', '');
  assert.match(fixed, /YOUR BRIEF/);
  assert.doesNotMatch(fixed, /IF NO ALLOWED MESSAGE|messages are the events|YOUR CONTRACT/);
  assert.match(prompts.turn(s, 'Analyst', [], null), /"blocked": "<reason, with the facts>"/);
  process.env.STJP_ROLE_CONTRACT = 'on';
  try { assert.match(prompts.system(s, 'Analyst', 'brief', ''), /YOUR CONTRACT/); } finally { delete process.env.STJP_ROLE_CONTRACT; }
});
