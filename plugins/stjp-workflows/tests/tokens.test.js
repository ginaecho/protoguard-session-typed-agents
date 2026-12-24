'use strict';
// Tokens that need not be spent: an amount written as an object is a number, an empty
// material is said to be empty, a text shown once in a turn is not shown again.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const facts = require('../lib/facts');
const nuscr = require('../lib/nuscr');
const prompts = require('../lib/role-prompts');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, content = '') => ({ message: { from, to, label, content } });

function promptSession(spec = {}) {
  return { task: 't', states: { A: 'ready' }, bounds: {}, log: [], notices: {},
    facts: { Report: spec }, efsms: { A: { transitions: [
      { src: 'ready', dst: 'end', dir: 'send', peer: 'B', label: 'Report' }] } } };
}

test('identical field-source rules are stated once without merging different permissions', () => {
  const s = promptSession({
    amount: { type: 'Money', source: 'received' }, count: { type: 'Int', source: 'received' },
    date: { type: 'Date', source: 'material' }, choice: { type: 'String', source: 'decided' },
    optional: { type: 'String', source: 'received', may_be_missing: true },
  });
  const text = prompts.turn(s, 'A', [], null);
  assert.match(text, /amount, count \(from your material, what every role knows or received messages; sums, differences, products and ratios of them allowed\)/);
  assert.match(text, /date \(from your material or what every role knows\)/);
  assert.match(text, /choice \(your own decision\)/);
  assert.match(text, /optional \(from your material, what every role knows or received messages;.*or "not supplied" when your facts do not give it\)/);
});

test('older sent facts stay lossless while exact repeated payloads are referenced in order', () => {
  const s = promptSession();
  const old = 'Evidence '.repeat(70) + 'TAIL fact: receiving location RCV-0003.';
  s.log = [
    { kind: 'send', step: 1, from: 'A', to: 'B', label: 'Original', payload: old },
    { kind: 'send', step: 2, from: 'A', to: 'B', label: 'Repeated', payload: old },
    { kind: 'send', step: 3, from: 'A', to: 'B', label: 'Correction', payload: 'location RCV-0004' },
    { kind: 'send', step: 4, from: 'B', to: 'C', label: 'Private', payload: 'OTHER_ROLE_SECRET' },
  ];
  const text = prompts.turn(s, 'A', [], null);
  assert.ok(text.includes(old), 'facts beyond character 400 must survive');
  assert.strictEqual(text.split(old).length - 1, 1);
  assert.match(text, /Repeated: the same text as your Original above/);
  assert.ok(text.indexOf('Original:') < text.indexOf('Repeated:'));
  assert.ok(text.indexOf('Repeated:') < text.indexOf('Correction: location RCV-0004'));
  assert.doesNotMatch(text, /OTHER_ROLE_SECRET/);
});

test('received object payloads keep all fields and deduplicate by their serialized value', () => {
  const payload = { amount: 500, note: 'Source evidence '.repeat(10), location: 'RCV-0003' };
  const text = prompts.turn(promptSession(), 'A', [
    { from: 'B', to: 'A', label: 'Input', payload },
    { from: 'B', to: 'A', label: 'Again', payload: { ...payload } },
  ], null);
  assert.ok(text.includes(JSON.stringify(payload)));
  assert.strictEqual(text.split(JSON.stringify(payload)).length - 1, 1);
  assert.doesNotMatch(text, /\[object Object\]/);
  assert.match(text, /Again: the same text as B's Input above/);
});

test('an amount object is its amount; other objects are not numbers', () => {
  assert.strictEqual(facts.parseNumber({ amount: 2400, currency: 'USD' }), 2400);
  assert.strictEqual(facts.parseNumber({ value: '1,040 USD' }), 1040);
  assert.strictEqual(facts.parseNumber({ amount: 1, total: 2 }), null);
  assert.strictEqual(facts.parseNumber({ amount: { n: 1 } }), null);
  assert.strictEqual(facts.typeProblem('Money', { amount: 180, currency: 'EUR' }), null);
});

test('an empty material is named as none, not left as an empty heading', { skip: !haveNuscr }, async () => {
  const c = compile({ workflow_name: 'W', steps: [M('A', 'B', 'Ask', 'a request'), M('B', 'A', 'Answer', 'the answer')] }, null, { honest: false });
  const r = await nuscr.check(c.source);
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, notices: c.notices }, enforcement: 'hard' });
  const text = prompts.system(s, 'B', { goal: 'answer', material: '' }, '');
  assert.match(text, /YOUR MATERIAL: none/);
  assert.doesNotMatch(prompts.system(s, 'B', { goal: 'answer', material: 'order 4471' }, ''), /none/);
});

test('a text received twice in one turn is shown once', { skip: !haveNuscr }, async () => {
  const c = compile({ workflow_name: 'W', steps: [M('A', 'B', 'Ask', 'a request'), M('A', 'B', 'Again', 'the same'), M('B', 'A', 'Answer', 'the answer')] }, null, { honest: false });
  const r = await nuscr.check(c.source);
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, notices: c.notices }, enforcement: 'hard' });
  const long = 'Revenue cannot be reported: the ledger shows 48,900 and billing 62,500, and the reconciliation note is missing.';
  engine.send(s, 'A', 'B', 'Ask', long);
  engine.send(s, 'A', 'B', 'Again', long);
  const inbox = engine.history(s, 'B').filter((m) => m.to === 'B');
  const turn = prompts.turn(s, 'B', inbox, null);
  assert.strictEqual(turn.split(long).length - 1, 1);
  assert.match(turn, /- from A, Again: the same text as A's Ask above/);
});

test('a received text is not wrapped: a text ending in ")" stays as written', { skip: !haveNuscr }, async () => {
  const c = compile({ workflow_name: 'W', steps: [M('A', 'B', 'Draft', 'a draft'), M('B', 'A', 'Answer', 'the answer')] }, null, { honest: false });
  const r = await nuscr.check(c.source);
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, notices: c.notices }, enforcement: 'hard' });
  engine.send(s, 'A', 'B', 'Draft', 'Sources: planning notice 2026/0412 (site: 12 Mill Street)');
  const turn = prompts.turn(s, 'B', engine.history(s, 'B').filter((m) => m.to === 'B'), null);
  // the newsroom Editor read "Street))" as a typo in the draft: the wrapper's bracket must not touch the text
  assert.match(turn, /- from A, Draft: Sources: planning notice 2026\/0412 \(site: 12 Mill Street\)\n/);
  assert.doesNotMatch(turn, /Street\)\)/);
});

test('STJP_ROLE_RULES=system: the answer rules move to the system text, the turn keeps a pointer', { skip: !haveNuscr }, async () => {
  const c = compile({ workflow_name: 'W', steps: [M('A', 'B', 'Ask', 'a request'), M('B', 'A', 'Answer', 'the answer')] }, null, { honest: false });
  const r = await nuscr.check(c.source);
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, notices: c.notices }, enforcement: 'hard' });
  s.escape = true;
  const before = process.env.STJP_ROLE_RULES;
  try {
    delete process.env.STJP_ROLE_RULES;
    assert.doesNotMatch(prompts.system(s, 'A', { goal: 'ask' }, ''), /YOUR ANSWER/);
    assert.match(prompts.turn(s, 'A', [], null), /Answer with JSON only.*"blocked"/s);
    process.env.STJP_ROLE_RULES = 'system';
    assert.match(prompts.system(s, 'A', { goal: 'ask' }, ''), /YOUR ANSWER \(every turn\): Answer with JSON only.*"blocked"/s);
    const turn = prompts.turn(s, 'A', [], null);
    assert.doesNotMatch(turn, /Answer with JSON only/);
    assert.match(turn, /Answer as YOUR ANSWER in your instructions says: JSON only\.$/);
  } finally {
    if (before === undefined) delete process.env.STJP_ROLE_RULES; else process.env.STJP_ROLE_RULES = before;
  }
});

// a role call loads nothing of the project: our test runs measured 13,400 input tokens per role
// call with the project's CLAUDE.md and settings, 2,400 without
test('a Claude role call is isolated from the project: no CLAUDE.md, skills, MCP servers or transcript', () => {
  const { roleIsolation } = require('../lib/roles');
  const args = roleIsolation({});
  assert.deepStrictEqual(args.slice(0, 2), ['--setting-sources', '"user"']);
  for (const flag of ['--no-session-persistence', '--disable-slash-commands', '--strict-mcp-config']) assert.ok(args.includes(flag), flag);
  assert.deepStrictEqual(roleIsolation({ STJP_ROLE_SETTING_SOURCES: '' }).slice(0, 2), ['--setting-sources', '""']);
});

test('a stateless turn carries the new inbox in full and the rest as retained facts: one line per distinct text, numbered', () => {
  const s = promptSession();
  const ask = 'please revise section 3: the totals do not reconcile with the ledger figures given';
  s.log = [
    { kind: 'send', step: 1, from: 'A', to: 'R', label: 'Draft', payload: 'draft v1' },
    { kind: 'send', step: 2, from: 'R', to: 'A', label: 'Revision', payload: ask },
    { kind: 'send', step: 3, from: 'A', to: 'R', label: 'Draft', payload: 'draft v2' },
    { kind: 'send', step: 4, from: 'R', to: 'A', label: 'Revision', payload: ask },
    { kind: 'send', step: 5, from: 'R', to: 'A', label: 'Revision', payload: 'last call: section 3' },
  ];
  const text = prompts.turn(s, 'A', [s.log[4]], null);
  assert.strictEqual(text.split(ask).length - 1, 1);                                   // the repeated request: once
  assert.match(text, /- \[2, 4\] from R, Revision: please revise/);                    // with every number, in order
  assert.match(text, /- \[1\] to R, Draft: draft v1\n- \[2, 4\] from R/);
  assert.match(text, /Messages you received since your last turn:\n- from R, Revision: last call: section 3/);
  assert.doesNotMatch(text, /\[5\]/);                                                  // the new message is not a retained fact
});
