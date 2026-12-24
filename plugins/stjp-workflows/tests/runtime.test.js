'use strict';
// The code-driven runtime with scripted roles (no LLM): scheduler, gate and ledger.
const test = require('node:test');
const assert = require('node:assert');
const engine = require('../lib/engine');
const { parseFsm } = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

// A asks B; B answers Yes (A asks again) or No(n: Int) (end)
const FSM = {
  A: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="B!Ask(q: String)", ];\n 1 -> 0 [label="B?Yes()", ];\n 1 -> 2 [label="B?No(n: Int)", ];\n }',
  B: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="A?Ask(q: String)", ];\n 1 -> 0 [label="A!Yes()", ];\n 1 -> 2 [label="A!No(n: Int)", ];\n }',
};
const session = () => engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
  analysis: { protocol: 'P', roles: ['A', 'B'], projections: { A: 'A', B: 'B' },
    efsms: { A: parseFsm(FSM.A), B: parseFsm(FSM.B) } } });
const msg = (to, label, payload = '') => JSON.stringify({ to, label, payload });

test('the runtime completes a session; the gate rejects and the role is asked again', async () => {
  const s = session();
  const backend = await createBackend({ backend: 'fake', replies: {
    A: [msg('B', 'Ask', 'first'), msg('B', 'Ask', 'second')],
    B: ['I think yes', msg('A', 'Yes'), msg('A', 'No', 'abc'), msg('A', 'No', '2')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete');
  assert.deepStrictEqual(s.log.filter((e) => e.kind === 'send').map((e) => `${e.from}:${e.label}`),
    ['A:Ask', 'B:Yes', 'A:Ask', 'B:No']);
  assert.strictEqual(s.rejected, 1);                       // No("abc") does not fit No(n: Int)
  assert.strictEqual(result.usage.A.calls, 2);             // A was asked only when it could send
  assert.strictEqual(result.usage.B.calls, 4);             // one no-JSON answer, one type rejection
});

test('a role that never gives an admissible message ends the run as role_failed', async () => {
  const backend = await createBackend({ backend: 'fake', replies: { A: Array(9).fill(msg('B', 'Nope')) } });
  const result = await runtime.run({ session: session(), backend });
  assert.strictEqual(result.outcome, 'role_failed');
  // no honest move is open there: the scheduler records the step it could not handle
  assert.match(result.error, /^A at step \d+ \(state .+\): no admissible message after 4 tries, and no honest move is open there/);
});

function twoMessages() {
  const s = session();
  s.efsms = Object.fromEntries(['A', 'B'].map((r) => [r, {
    initial: 0, accepting: [2], transitions: ['First', 'Second'].map((label, i) => ({
      src: i, dst: i + 1, dir: r === 'A' ? 'send' : 'receive',
      peer: r === 'A' ? 'B' : 'A', label, payload: 'x: Int, note: String',
    })),
  }]));
  s.facts = { First: { x: { type: 'Int', source: 'decided' } },
    Second: { x: { type: 'Int', source: 'decided' } } };
  s.states = { A: 0, B: 0 };
  return s;
}

test('checks see earlier messages in the same batch before any action commits', async () => {
  const s = twoMessages();
  s.checks = { Second: ['Second.x == First.x'] };
  const backend = await createBackend({ backend: 'fake', replies: {
    A: [JSON.stringify([{ to: 'B', label: 'First', payload: { x: 1 } },
      { to: 'B', label: 'Second', payload: { x: 2 } }])],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'role_failed');
  assert.strictEqual(s.step, 0, 'an invalid batch must not commit its precondition notice or first message');
  assert.ok(s.log.some((e) => e.kind === 'reject' && /Second.x == First.x/.test(e.reason)));
});

test('object brief instructions without material cannot back a material fact', async () => {
  const s = twoMessages();
  s.facts.First.x.source = 'material';
  const backend = await createBackend({ backend: 'fake', replies: { A: [msg('B', 'First', { x: 5000 })] } });
  const result = await runtime.run({ session: s, backend, briefs: {
    A: { goal: 'Never quote a price of 5000', rules: 'Do not invent figures' },
  } });
  assert.strictEqual(result.outcome, 'role_failed');
  assert.strictEqual(s.step, 0);
});

test('known-false conditions stay closed even when no option remains', async () => {
  for (const notice of [false, true]) {
    const s = session();
    if (notice) s.notices = { Ask: { when: 'forbidden condition' } };
    s.conditions = { Ask: 'Known.x > 200' };
    s.facts = { Known: { x: { type: 'Int', source: 'decided' } } };
    s.log.push({ kind: 'send', step: 0, from: 'A', to: 'B', label: 'Known', payload: '{"x":100}' });
    const backend = await createBackend({ backend: 'fake', replies: { A: [msg('B', 'Ask', 'forbidden')] } });
    const result = await runtime.run({ session: s, backend });
    assert.notStrictEqual(result.outcome, 'complete');
    assert.strictEqual(s.step, 0);
    assert.ok(s.log.some((e) => e.kind === 'condition' && e.label === 'Ask' && e.result === false));
  }
});

test('the message budget caps a batch and automatic notices per admission', async () => {
  for (const automatic of [false, true]) {
    const s = twoMessages();
    if (automatic) {
      s.notices = { Second: { when: 'chosen' } };
      delete s.facts.Second;
      s.efsms.A.transitions[1].payload = 'note: String';
      s.efsms.B.transitions[1].payload = 'note: String';
    }
    const backend = await createBackend({ backend: 'fake', replies: {
      A: [JSON.stringify([{ to: 'B', label: 'First', payload: { x: 1 } },
        { to: 'B', label: 'Second', payload: { x: 1 } }])],
    } });
    const result = await runtime.run({ session: s, backend, maxSteps: 1 });
    assert.strictEqual(result.outcome, 'step_limit');
    assert.strictEqual(s.step, 1);
    assert.strictEqual(s.log.filter((e) => e.kind === 'send').length, 1);
  }
});
