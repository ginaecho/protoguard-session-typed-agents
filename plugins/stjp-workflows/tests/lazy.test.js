'use strict';
// Lazy branch notices: a role that takes part in a branch only later is told which branch was taken
// just before its first part, not at the head of the branch; the runtime still completes the run
// (the program sends the delayed notice when it is the decider's only next message). Opt-in: the default tells every role
// at the head of the branch ("lazy_notices": true, STJP_LAZY_NOTICES=on or { lazyNotices: true } turn it on).
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, content = '') => ({ message: { from, to, label, content } });
const reply = (to, label, payload = 'x') => JSON.stringify({ to, label, payload });
const LAB = { workflow_name: 'Lab', steps: [
  M('Doctor', 'Lab', 'Sample', 'the blood sample'),
  { decision: { by: 'Lab', not_decided: false, branches: [
    { when: 'abnormal', steps: [M('Lab', 'Doctor', 'AbnormalResult', 'the abnormal result'), M('Doctor', 'Patient', 'Call', 'the doctor calls')] },
    { when: 'normal', steps: [M('Lab', 'Patient', 'NormalResult', 'all normal')] }] } }] };

test('the Patient hears of the abnormal branch only after the Doctor has the result', () => {
  const c = compile(LAB, ['Doctor', 'Lab', 'Patient'], { lazyNotices: true });
  assert.ok(c.ok, (c.errors || []).join('\n'));
  const lines = c.source.split('\n').map((l) => l.trim());
  const result = lines.findIndex((l) => l.startsWith('AbnormalResult('));
  const told = lines.findIndex((l, i) => i > lines.findIndex((x) => x.startsWith('choice at Lab')) && / from Lab to Patient;$/.test(l) && /note: String/.test(l));
  assert.ok(result > 0 && told > result, c.source);
  const eager = compile(LAB, ['Doctor', 'Lab', 'Patient']);
  const e = eager.source.split('\n').map((l) => l.trim());
  assert.ok(e.findIndex((l) => / from Lab to Patient;$/.test(l) && /note: String/.test(l)) < e.findIndex((l) => l.startsWith('AbnormalResult(')));
});

test('a run through the abnormal branch completes with the delayed notice', { skip: !haveNuscr }, async () => {
  const c = compile({ ...LAB, lazy_notices: true }, ['Doctor', 'Lab', 'Patient']);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  const s = engine.newSession({ id: 'z', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds, notices: c.notices, descriptions: c.descriptions } });
  const abnormal = Object.keys(c.notices).find((l) => c.notices[l].when === 'abnormal');
  const first = s.efsms.Lab.transitions.find((t) => t.dir === 'send' && t.label === abnormal).peer;
  const backend = await createBackend({ backend: 'fake', replies: {
    Doctor: [reply('Lab', 'Sample'), reply('Patient', 'Call', 'please come in')],
    Lab: [reply(first, abnormal, 'abnormal'), reply('Doctor', 'AbnormalResult', 'high')],
    Patient: [],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete', `${result.error} ${JSON.stringify(s.log.filter((e) => e.kind === 'send').map((e) => `${e.from}>${e.to}:${e.label}`))}`);
  const sends = s.log.filter((e) => e.kind === 'send').map((e) => `${e.to}:${e.label}`);
  assert.ok(sends.indexOf('Doctor:AbnormalResult') < sends.findIndex((x) => x.startsWith('Patient:') && x.endsWith(abnormal)), sends.join(' '));
});
