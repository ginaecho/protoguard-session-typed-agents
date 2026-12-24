'use strict';
// The optional confidence gate and the Undecided branch, with scripted roles (no LLM).
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const confidence = require('../lib/confidence');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');
const undecided = require('../lib/undecided');

// A decides Yes or No for B; the third branch is the Undecided branch the code may send
const FSM = {
  A: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="B!Yes()", ];\n 0 -> 1 [label="B!No()", ];\n 0 -> 1 [label="B!Undecided(reason: String)", ];\n }',
  B: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="A?Yes()", ];\n 0 -> 1 [label="A?No()", ];\n 0 -> 1 [label="A?Undecided(reason: String)", ];\n }',
};
function session(gate = { threshold: 0.7, retries: 2, labels: ['Undecided'] }) {
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: 'P', roles: ['A', 'B'], projections: { A: 'A', B: 'B' },
      efsms: { A: nuscr.parseFsm(FSM.A), B: nuscr.parseFsm(FSM.B) } } });
  if (gate) s.confidence = gate;
  return s;
}
const msg = (to, label, conf) => JSON.stringify({ to, label, payload: '', ...(conf === undefined ? {} : { confidence: conf }) });
const sends = (s) => s.log.filter((e) => e.kind === 'send').map((e) => `${e.from}>${e.to}:${e.label}`);

// a scripted backend that also keeps every prompt it was given
function recording(replies) {
  const prompts = {};
  return { prompts, backend: { close: async () => {}, async open(role, system) {
    const queue = [...(replies[role] || [])];
    prompts[role] = [system];
    return { close: async () => {}, async ask(text) {
      prompts[role].push(text);
      return { text: queue.shift() || '', usage: { calls: 1, input: 0, output: 0, cacheRead: 0, cacheWrite: 0 } };
    } };
  } } };
}

test('settings: off by default; on gives 0.7 and 2; env and flags override; bad values are refused', () => {
  assert.strictEqual(confidence.settings({}, {}, {}), null);
  assert.deepStrictEqual(confidence.settings({ confidence: 'on' }, {}, {}), { threshold: 0.7, retries: 2 });
  assert.deepStrictEqual(confidence.settings({ confidence: 'on', confidence_threshold: 0.6 },
    { STJP_CONFIDENCE_RETRIES: '1' }, { 'confidence-threshold': '0.9' }), { threshold: 0.9, retries: 1 });
  assert.strictEqual(confidence.settings({ confidence: 'on' }, { STJP_CONFIDENCE: 'off' }, {}), null);
  assert.deepStrictEqual(confidence.settings({}, {}, { confidence: true }), { threshold: 0.7, retries: 2 });
  assert.throws(() => confidence.settings({}, {}, { confidence: true, 'confidence-threshold': '1.5' }), /threshold/);
  assert.throws(() => confidence.settings({}, {}, { confidence: true, 'confidence-retries': '-1' }), /retries/);
});

test('config: the confidence settings are checked and stored', () => {
  process.env.STJP_PROJECT_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-conf-'));
  const config = require('../lib/config');
  assert.strictEqual(config.set('confidence', 'true'), 'on');
  assert.strictEqual(config.set('confidence_threshold', '0.5'), 0.5);
  assert.throws(() => config.set('confidence_retries', 'two'), /confidence_retries/);
  assert.deepStrictEqual(confidence.settings(config.get(), {}, {}), { threshold: 0.5, retries: 2 });
});

test('a low score is not delivered; the role decides again and its next score is admitted', async () => {
  const s = session();
  const { backend, prompts } = recording({ A: [msg('B', 'Yes', 0.4), msg('B', 'No', 0.9)] });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete');
  assert.deepStrictEqual(sends(s), ['A>B:No']);
  assert.strictEqual(s.log.find((e) => e.kind === 'send').confidence, 0.9);
  assert.strictEqual(s.log.filter((e) => e.kind === 'low_confidence').length, 1);
  assert.match(prompts.A[1], /This is a decision/);
  assert.doesNotMatch(prompts.A[1], /Undecided/);         // the added label is hidden from the role
  assert.match(prompts.A[2], /confidence 0.4 is below 0.7/);
});

test('a score that stays low stops the run: the code sends Undecided and the outcome is undecided', async () => {
  const s = session();
  const backend = await createBackend({ backend: 'fake', replies: { A: [msg('B', 'Yes', 0.3), msg('B', 'Yes', 0.5), msg('B', 'No', 0.6)] } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'undecided');
  assert.match(result.error, /cannot decide at A: Yes \| No; confidence 0.3, 0.5, 0.6 after 3 tries \(threshold 0.7\)/);
  assert.deepStrictEqual(sends(s), ['A>B:Undecided']);
  assert.ok(engine.status(s).complete);                    // every role reached the end by the protocol
  assert.strictEqual(result.usage.A.calls, 3);
  assert.strictEqual(result.usage.B.calls, 0);
});

test('a decision without a score is asked again; a role may not send Undecided itself', async () => {
  const s = session();
  const backend = await createBackend({ backend: 'fake', replies: { A: [msg('B', 'Yes'), msg('B', 'Undecided', 0.9), msg('B', 'Yes', 0.8)] } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete');
  assert.deepStrictEqual(sends(s), ['A>B:Yes']);
  assert.strictEqual(s.turns.filter((t) => t.rejected).length, 2);
});

test('without the Undecided branch (fallback), a low score still stops the run, with no message', async () => {
  const s = session({ threshold: 0.7, retries: 0, labels: [], fallback: 'nuScr rejected' });
  const backend = await createBackend({ backend: 'fake', replies: { A: [msg('B', 'Yes', 0.1)] } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'undecided');
  assert.strictEqual(result.undecided.relayed, 0);
  assert.deepStrictEqual(sends(s), []);
});

test('with the gate off, nothing changes: no score is asked and none is needed', async () => {
  const s = session(null);
  const { backend, prompts } = recording({ A: [msg('B', 'Yes')] });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete');
  assert.doesNotMatch(prompts.A.join('\n'), /confidence/i);
});

const RELAY = `global protocol P(role R, role A, role B) {
  rec Loop {
    choice at R {
      Go(x: String) from R to A;  // @max Go 3
      Pass(x: String) from A to B;
      continue Loop;
    } or {
      Stop(x: String) from R to A;
      Done(x: String) from A to B;
    }
  }
}`;

test('the transform relays Undecided along the first sender of each role and keeps comments', () => {
  const t = undecided.addBranches(RELAY);
  assert.deepStrictEqual(t.labels, ['Undecided']);
  assert.match(t.source, /\} or \{\s*Undecided\(reason: String\) from R to A;\s*Undecided\(reason: String\) from A to B;\s*\}/);
  assert.match(t.source, /\/\/ @max Go 3/);
});

test('copies of one choice share a label, and continue goes to the nearest rec of that name', () => {
  const src = `global protocol P(role R, role S, role T) {
  choice at R {
    One() from R to S; One() from R to T;
    rec M { choice at S { Pay() from S to T; } or { Ask() from S to T; continue M; } }
  } or {
    Two() from R to S; Two() from R to T;
    rec M { choice at S { Pay() from S to T; } or { Ask() from S to T; continue M; } }
  }
}`;
  const t = undecided.addBranches(src);
  assert.deepStrictEqual(t.labels, ['Undecided', 'Undecided2']);
  assert.strictEqual(t.source.match(/Undecided2\(reason: String\) from S to T;/g).length, 2);
});

test('nuScr accepts the transformed protocol, and the code relays the stop to every role',
  { skip: !fs.existsSync(nuscr.livePath()) && 'nuScr is not installed' }, async () => {
    const prepared = await confidence.prepare({ source: RELAY, analysis: null });
    assert.strictEqual(prepared.fallback, null);
    const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard', analysis: prepared.analysis });
    s.confidence = { threshold: 0.7, retries: 1, labels: prepared.labels };
    const backend = await createBackend({ backend: 'fake', replies: { R: [msg('A', 'Go', 0.2), msg('A', 'Stop', 0.2)] } });
    const result = await runtime.run({ session: s, backend });
    assert.strictEqual(result.outcome, 'undecided');
    assert.deepStrictEqual(sends(s), ['R>A:Undecided', 'A>B:Undecided']);
    assert.ok(engine.status(s).complete);
  });
