'use strict';
// Shared facts and relayed evidence: the gate counts the briefs' _shared facts as the role's own, and the
// system text says so and tells the role that a message stating a document is that document here.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const prompts = require('../lib/role-prompts');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: label, ...extra } });
const act = (to, label, payload) => JSON.stringify({ to, label, payload });

const LOAN = { workflow_name: 'Loan', rules: [], steps: [
  M('Applicant', 'Analyst', 'Request', { fields: { payment: { type: 'Money', source: 'material' } }, can_fail: false }),
  M('Analyst', 'Applicant', 'Done'),
] };
const SHARED = 'Application LA-4471. The new loan\'s monthly payment is 600 USD.';

async function session(wf) {
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  const s = engine.newSession({ id: 'e', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  s.escape = true;
  return s;
}
async function go(shared) {
  const s = await session(LOAN);
  const backend = await createBackend({ backend: 'fake', replies: {
    Applicant: [act('Analyst', 'Request', { payment: 600 })],
    Analyst: [act('Applicant', 'Done', 'ok')],
  } });
  const result = await runtime.run({ session: s, backend, briefs: { Applicant: { material: '' } }, shared, refereeSettings: null });
  return { s, result };
}

test('a figure that only the shared facts give is admitted by the gate', { skip: !haveNuscr }, async () => {
  const { s, result } = await go(SHARED);
  assert.deepStrictEqual(s.log.filter((e) => e.kind === 'reject'), []);
  assert.strictEqual(result.outcome, 'complete');
});

test('the same figure without shared facts is rejected', { skip: !haveNuscr }, async () => {
  const { s } = await go('');
  const rejects = s.log.filter((e) => e.kind === 'reject').map((e) => e.reason).join('\n');
  assert.match(rejects, /payment = 600 is not a figure in your material/);
});

test('the system text names the shared facts as a source and carries the EVIDENCE paragraph', () => {
  const session = { task: 'Loan', efsms: { Analyst: { transitions: [] } }, bounds: {} };
  const text = prompts.system(session, 'Analyst', { material: 'Payslips: salary 3,200 USD' }, SHARED);
  assert.match(text, /WHAT EVERY ROLE KNOWS:\n.*600 USD/);
  assert.match(text, /from here, from what\nevery role knows, or from the messages you receive/);
  assert.match(text, /EVIDENCE: the facts in this text and in the messages are the case's documents/);
  assert.match(text, /that document here: do not ask for or wait for an original that no role holds/);
  assert.match(text, /still stop you honestly/);
  assert.ok(text.indexOf('EVIDENCE:') > text.indexOf('YOUR BRIEF'), 'after the brief');
  const none = prompts.system(session, 'Analyst', { material: '' }, SHARED);
  assert.match(none, /comes from what every role knows or from the messages you receive/);
  assert.match(prompts.system(session, 'Analyst', 'plain brief', ''), /EVIDENCE:/);
});
