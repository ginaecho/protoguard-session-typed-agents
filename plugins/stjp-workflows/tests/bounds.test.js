'use strict';
// Termination in code: loop bounds (@max) checked by `stjp plan`, enforced by the gate and
// the scheduler, and the runtime's livelock guard and step budget.
const test = require('node:test');
const assert = require('node:assert');
const bounds = require('../lib/bounds');
const engine = require('../lib/engine');
const { parseFsm } = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

// A asks B; B answers Yes (A asks again) or No (end)
const FSM = {
  A: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="B!Ask(q: String)", ];\n 1 -> 0 [label="B?Yes()", ];\n 1 -> 2 [label="B?No(n: Int)", ];\n }',
  B: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="A?Ask(q: String)", ];\n 1 -> 0 [label="A!Yes()", ];\n 1 -> 2 [label="A!No(n: Int)", ];\n }',
};
const analysis = (loopBounds = {}) => ({ protocol: 'P', roles: ['A', 'B'], projections: { A: 'A', B: 'B' },
  efsms: { A: parseFsm(FSM.A), B: parseFsm(FSM.B) }, bounds: loopBounds });
const session = (loopBounds) => engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
  analysis: analysis(loopBounds) });
const msg = (to, label, payload = '') => JSON.stringify({ to, label, payload });

test('parseBounds reads @max comments', () => {
  assert.deepStrictEqual(bounds.parseBounds('Yes() from B to A; // @max Yes 3\n// @max Ask 4'), { Yes: 3, Ask: 4 });
});

test('the static check rejects an unbounded loop and accepts a bounded one', () => {
  assert.match(bounds.check(analysis(), {}).join('\n'), /loop through Ask, Yes .* has no bound/);
  assert.deepStrictEqual(bounds.check(analysis({ Yes: 2 }), { Yes: 2 }), []);
});

test('the static check rejects a bound on a send with no alternative, and an unknown label', () => {
  const problems = bounds.check(analysis({ Ask: 2, Maybe: 1 }), { Ask: 2, Maybe: 1 }).join('\n');
  assert.match(problems, /A has no other choice where it sends Ask/);
  assert.match(problems, /@max names Maybe/);
});

test('the gate and the scheduler enforce a bound: the decider must take the other branch', () => {
  const s = session({ Yes: 2 });
  for (let i = 0; i < 2; i++) {
    assert.ok(engine.send(s, 'A', 'B', 'Ask', 'q').admitted);
    assert.ok(engine.send(s, 'B', 'A', 'Yes', '').admitted);
  }
  assert.ok(engine.send(s, 'A', 'B', 'Ask', 'q').admitted);
  assert.deepStrictEqual(engine.allowedSends(s, 'B').map((a) => a.label), ['No']);
  const v = engine.send(s, 'B', 'A', 'Yes', '');
  assert.strictEqual(v.admitted, false);
  assert.match(v.reason, /Yes has reached its bound \(@max 2\)/);
  assert.ok(engine.send(s, 'B', 'A', 'No', '0').admitted);
  assert.ok(engine.status(s).complete);
});

test('the runtime stops a livelock: the same cycle four times in a row', async () => {
  const backend = await createBackend({ backend: 'fake', replies: {
    A: Array(20).fill(msg('B', 'Ask', 'again')), B: Array(20).fill(msg('A', 'Yes')) } });
  const s = session();
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'livelock');
  assert.strictEqual(s.step, 8);
  assert.match(result.error, /A -> B : Ask, B -> A : Yes/);
});

test('a bounded loop is ended by its bound, not by the livelock guard, and completes', async () => {
  const backend = await createBackend({ backend: 'fake', replies: {
    A: Array(20).fill(msg('B', 'Ask', 'again')),
    B: [...Array(6).fill(msg('A', 'Yes')), msg('A', 'No', '0')] } });
  const s = session({ Yes: 5 });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete');
  assert.strictEqual(s.log.filter((e) => e.kind === 'send' && e.label === 'Yes').length, 5);
  assert.strictEqual(s.rejected, 1);                       // the sixth Yes, stopped by the gate
});

test('the runtime stops at its step budget', async () => {
  const backend = await createBackend({ backend: 'fake', replies: {
    A: ['a', 'b', 'c', 'd', 'e'].map((p) => msg('B', 'Ask', p)), B: Array(5).fill(msg('A', 'Yes')) } });
  const s = session();
  const result = await runtime.run({ session: s, backend, maxSteps: 3 });
  assert.ok(['step_limit', 'livelock'].includes(result.outcome));
  assert.ok(s.step <= 4);
  assert.strictEqual(runtime.defaultMaxSteps(session()), 40);
});
