'use strict';
// Unit tests (no nuScr needed): node --test tests/
const test = require('node:test');
const assert = require('node:assert');
const engine = require('../lib/engine');
const { actionIn, markerOf } = require('../lib/hooks');
const { parseFsm } = require('../lib/nuscr');

// A sends Ask to B; B chooses Yes (loop) or No (end), as nuScr would project it
const FSM = {
  A: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="B!Ask(q: String)", ];\n 1 -> 0 [label="B?Yes()", ];\n 1 -> 2 [label="B?No(n: Int)", ];\n }',
  B: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="A?Ask(q: String)", ];\n 1 -> 0 [label="A!Yes()", ];\n 1 -> 2 [label="A!No(n: Int)", ];\n }',
};
const analysis = () => ({
  protocol: 'P', roles: ['A', 'B'], projections: {},
  efsms: { A: parseFsm(FSM.A), B: parseFsm(FSM.B) },
});
const session = () => engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, analysis: analysis(), enforcement: 'hard' });

test('parseFsm reads states, transitions and final states', () => {
  const e = parseFsm(FSM.A);
  assert.strictEqual(e.initial, '0');
  assert.deepStrictEqual(e.accepting, ['2']);
  assert.deepStrictEqual(e.transitions[0], { src: '0', dst: '1', dir: 'send', peer: 'B', label: 'Ask', payload: 'q: String' });
});

test('scheduler offers only roles with an enabled send', () => {
  const s = session();
  assert.deepStrictEqual(engine.frontier(s).map((f) => f.role), ['A']);
});

test('gate admits the protocol order and rejects anything else', () => {
  const s = session();
  assert.strictEqual(engine.send(s, 'B', 'A', 'Yes', '').admitted, false);   // B must wait
  assert.strictEqual(engine.send(s, 'A', 'B', 'Ask', 'why?').admitted, true);
  assert.deepStrictEqual(engine.frontier(s).map((f) => f.role), ['B']);
  assert.strictEqual(engine.send(s, 'B', 'A', 'No', 'many').admitted, false); // Int payload
  assert.strictEqual(engine.send(s, 'B', 'A', 'No', '3').admitted, true);
  assert.strictEqual(engine.status(s).complete, true);
  assert.strictEqual(s.rejected, 2);
});

test('loops run through the protocol again', () => {
  const s = session();
  engine.send(s, 'A', 'B', 'Ask', 'q1');
  engine.send(s, 'B', 'A', 'Yes', '');
  assert.deepStrictEqual(engine.frontier(s).map((f) => f.role), ['A']);
  assert.strictEqual(engine.history(s, 'A').length, 2);
});

test('hooks find the marker and the JSON action', () => {
  assert.deepStrictEqual(markerOf({ description: '[stjp:Searcher] go' }), { role: 'Searcher', session: undefined });
  assert.strictEqual(markerOf({ description: 'plain task' }), null);
  assert.deepStrictEqual(actionIn('notes {"x":1} then {"to":"B","label":"Ask","payload":"q"}'),
    { to: 'B', label: 'Ask', payload: 'q' });
  assert.strictEqual(actionIn('no action here'), null);
});

test('hard enforcement refuses a background STJP launch (its answer would bypass the gate)', () => {
  const os = require('os'), fs = require('fs'), path = require('path');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-test-'));
  process.env.STJP_PROJECT_DIR = dir;
  process.env.STJP_ENFORCEMENT = 'hard';
  const { beforeLaunch } = require('../lib/hooks');
  const verdict = beforeLaunch({ description: '[stjp:A] go', run_in_background: true });
  assert.strictEqual(verdict.allow, false);
  assert.match(verdict.message, /foreground/);
  fs.rmSync(dir, { recursive: true, force: true });
});

test('the gate hook admits several actions from one answer, in order', () => {
  const os = require('os'), fs = require('fs'), path = require('path');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-test-'));
  process.env.STJP_PROJECT_DIR = dir;
  process.env.STJP_ENFORCEMENT = 'hard';
  const sessions = require('../lib/sessions');
  const { afterResult } = require('../lib/hooks');
  const twoSends = {
    A: parseFsm('digraph G {\n 0 -> 1 [label="B!X()", ];\n 1 -> 2 [label="B!Y(n: Int)", ];\n }'),
    B: parseFsm('digraph G {\n 0 -> 1 [label="A?X()", ];\n 1 -> 2 [label="A?Y(n: Int)", ];\n }'),
  };
  const s = engine.newSession({ id: 'two', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: 'P', roles: ['A', 'B'], projections: {}, efsms: twoSends } });
  sessions.save(s);
  sessions.activate(s.id);
  const verdict = afterResult({ description: '[stjp:A]' },
    'done {"to":"B","label":"X","payload":""} and {"to":"B","label":"Y","payload":"2"}');
  assert.strictEqual(verdict.block, false);
  assert.match(verdict.message, /ADMITTED #1[\s\S]*ADMITTED #2/);
  assert.strictEqual(engine.status(sessions.load()).complete, true);
  fs.rmSync(dir, { recursive: true, force: true });
});
