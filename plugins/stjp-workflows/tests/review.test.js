'use strict';
process.env.STJP_REDO = '0';   // these tests script the plain honest stop; the bounded redo (on by default) is tested in redo.test.js
// Regression tests for the compiler review (inputs in tests/fixtures). The nuScr tests skip
// when nuScr is not installed.
const fs = require('fs');
const path = require('path');
const test = require('node:test');
const assert = require('node:assert');
const bounds = require('../lib/bounds');
const { compile, rolesOf } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const fixture = (name) => JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', name), 'utf8'));
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: '', ...extra } });
const D = (by, branches, extra = {}) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })), ...extra } });
const L = (name, steps, max) => ({ loop: { name, steps, ...(max ? { max } : {}) } });
const R = (name) => ({ repeat: name });
const reply = (to, label, payload = 'x') => JSON.stringify({ to, label, payload });

async function accepted(c) {
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  assert.deepStrictEqual(bounds.checkSource(c.source, c.bounds), []);
  return r;
}

test('a decision whose branches start at different receivers gets notices, and nuScr accepts it', { skip: !haveNuscr }, async () => {
  await accepted(compile(fixture('dir2.json')));
});

test('an "after" rule is not exempted by a not-decided list that loops back', () => {
  const c = compile(fixture('fn.json'), null, { requireRules: true });
  assert.strictEqual(c.ok, false);
  assert.match(c.errors.join(), /a path sends Question and completes without Confirmation/);
});

test('a not-decided branch that can loop back is not marked as a stop', () => {
  const c = compile(fixture('ndnest.json'));
  assert.ok(c.ok, c.errors);
  const nd = Object.entries(c.notices).find(([l, n]) => n.kind === 'not_decided' && n.by === 'AP' && !l.endsWith('Info'));
  assert.ok(nd);
  assert.strictEqual(nd[1].stop, false);
});

test('the repeating branches of one loop share one budget', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'Budget', steps: [L('Rev', [M('A', 'B', 'Draft'),
    D('B', [['minor', [M('B', 'A', 'Minor'), R('Rev')]], ['major', [M('B', 'A', 'Major'), R('Rev')]], ['ok', [M('B', 'A', 'Ok')]]])], 1)] };
  const c = compile(wf);
  const r = await accepted(c);
  const tags = Object.keys(c.bounds);
  assert.strictEqual(tags.length, 2);
  assert.deepStrictEqual([...c.boundGroups[tags[0]]].sort(), [...tags].sort());
  assert.match(c.source, new RegExp(`// @max ${tags.join(',')}|// @max ${[...tags].reverse().join(',')}`));
  const s = engine.newSession({ id: 'b', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds, boundGroups: c.boundGroups } });
  s.log.push({ kind: 'send', label: tags[0] });                               // one repeat through the first branch
  assert.ok(bounds.exhausted(s, tags[1]), 'the other repeating branch is used up as well');
});

test('a generated Info label never takes a user label', () => {
  const wf = { workflow_name: 'x', steps: [L('L', [M('A', 'B', 'Draft'),
    D('B', [['revise', [M('B', 'C', 'Note'), R('L')]], ['ok', [M('B', 'A', 'ReviseInfo'), M('A', 'C', 'Done')]]], { not_decided: false })], 2)] };
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  assert.ok(!c.notices.ReviseInfo, 'ReviseInfo stays a business message');
});

test('two loops in a row with the same name stay separate; same-name loops keep their own max', { skip: !haveNuscr }, async () => {
  const c = compile(fixture('same.json'));
  await accepted(c);
  assert.match(c.source, /LegalChanges\(content: String\) from Legal to Writer;\s*continue Review2;/);
  const two = compile({ workflow_name: 'x', steps: [D('A', [
    ['one', [L('Fix', [M('A', 'B', 'P'), D('B', [['again', [M('B', 'A', 'Q'), R('Fix')]], ['done', [M('B', 'A', 'R1')]]])], 20)]],
    ['two', [L('Fix', [M('A', 'B', 'S'), D('B', [['again', [M('B', 'A', 'T'), R('Fix')]], ['done', [M('B', 'A', 'R2')]]])], 1)]]])] });
  assert.ok(two.ok, two.errors);
  assert.deepStrictEqual(Object.values(two.bounds).sort((a, b) => a - b), [1, 20]);
});

test('an honest stop left alone in the last unrolled round keeps its stop marker', { skip: !haveNuscr }, async () => {
  // the outer loop's only exit is "not decided"; it is unrolled because the inner loop continues it
  const wf = { workflow_name: 'Rounds', steps: [L('Outer', [M('A', 'B', 'Task'),
    L('Inner', [M('B', 'C', 'Try'), D('C', [['fail', [M('C', 'B', 'Fail'), R('Inner')]], ['pass', [M('C', 'B', 'Pass'), R('Outer')]]])])], 1)] };
  const c = compile(wf);
  await accepted(c);
  assert.ok(Object.values(c.notices).some((n) => n.kind === 'not_decided' && n.stop));
});

test('role names, roles inside honest lists, and an empty not-decided list', () => {
  assert.match(compile({ steps: [M('Tax-Verifier', 'B', 'X')] }, ['Tax-Verifier', 'B']).errors.join(), /role names must be letters/);
  assert.ok(rolesOf({ steps: [M('A', 'B', 'X'), D('B', [['a', []], ['b', []]], { not_decided: [M('B', 'Auditor', 'Ask')] })] }).includes('Auditor'));
  const c = compile({ workflow_name: 'x', steps: [M('A', 'B', 'X'), D('B', [['a', [M('B', 'A', 'Y')]], ['b', [M('B', 'A', 'Z')]]], { not_decided: [] })] });
  assert.match(c.source, /InterimResult/);
});

test('the program sends the hand-off after an honest stop; the role is asked once', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'Classify', steps: [M('Fetcher', 'Analyst', 'Figures'),
    D('Analyst', [['high', [M('Analyst', 'Writer', 'High')]], ['standard', [M('Analyst', 'Writer', 'Standard')]]]),
    M('Writer', 'Fetcher', 'Report')] };
  const c = compile(wf);
  const r = await accepted(c);
  assert.ok(Object.keys(c.relays).length >= 1);
  const s = engine.newSession({ id: 'h', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays } });
  s.escape = true;
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [reply('Analyst', 'Figures', 'ledger 48900, billing 62500')],
    Analyst: ['{"blocked": "the sources conflict"}'],
    Writer: [reply('Fetcher', 'InterimResult', 'interim: revenue unresolved')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'unresolved', result.error);
  assert.strictEqual(result.usage.Analyst.calls, 1);
  const relay = s.log.find((e) => e.kind === 'send' && c.relays[e.label]);
  assert.ok(relay && relay.auto && /could not go on: the sources conflict/.test(relay.payload));
  assert.ok(engine.history(s, 'Fetcher').some((m) => m.label === 'InterimResult'));
});

test('a decider who also writes the notices the program sends is asked once, with no rejection', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'Pay', steps: [M('Clerk', 'Manager', 'Request'), D('Manager', [
    ['approve', [M('Manager', 'Clerk', 'Approved'), M('Bank', 'Clerk', 'Paid'), M('Auditor', 'Clerk', 'Logged')]],
    ['reject', [M('Manager', 'Auditor', 'Rejected'), M('Auditor', 'Clerk', 'Filed'), M('Bank', 'Clerk', 'Held')]]],
  { not_decided: false })] };
  const c = compile(wf);
  const r = await accepted(c);
  const s = engine.newSession({ id: 'n', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays } });
  const all = ['Clerk', 'Bank', 'Auditor'].map((to) => ({ to, label: 'Approve', payload: 'within budget' }));
  const backend = await createBackend({ backend: 'fake', replies: {
    Clerk: [reply('Manager', 'Request', 'pay 400')],
    // the whole branch in one answer, wrapped in an "actions" list
    Manager: [JSON.stringify({ actions: [...all, { to: 'Clerk', label: 'Approved', payload: 'approved' }] })],
    Bank: [reply('Clerk', 'Paid', 'paid')],
    Auditor: [reply('Clerk', 'Logged', 'logged')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete', result.error);
  assert.strictEqual(s.rejected, 0);
  assert.strictEqual(result.usage.Manager.calls, 1);
  assert.strictEqual(s.log.filter((e) => e.kind === 'send' && e.label === 'Approve').length, 3);
  assert.ok(s.log.find((e) => e.kind === 'send' && e.label === 'Approve' && !e.auto).note === 'within budget');
});

// ---- review round 2

// a session for a compiled workflow, run by a scripted backend: each role answers with the
// first message it may send now whose label matches one of its patterns
async function scripted(wf, script) {
  const c = compile(wf);
  const r = await accepted(c);
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      boundGroups: c.boundGroups, notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks } });
  s.escape = true;
  const backend = { open: async (role) => ({
    ask: async () => {
      const allowed = engine.allowedSends(s, role);
      for (const [pattern, payload] of script[role] || []) {
        const a = allowed.find((x) => pattern.test(x.label));
        if (a) return { text: reply(a.to, a.label, payload), usage: { calls: 1 } };
      }
      return { text: 'no idea', usage: { calls: 1 } };
    },
    close: async () => {},
  }) };
  const result = await runtime.run({ session: s, backend });
  const sent = s.log.filter((e) => e.kind === 'send');
  return { c, s, result, sent, labels: sent.map((e) => e.label).join(' ') };
}

test('A: a loop inside a not-decided branch keeps that branch an honest stop', { skip: !haveNuscr }, async () => {
  const wf = fixture('innerloop.json');
  const c = compile(wf, null, { requireRules: true });
  assert.ok(c.ok, c.errors);
  const nd = Object.values(c.notices).find((n) => n.kind === 'not_decided' && n.by === 'Manager');
  assert.strictEqual(nd.stop, true);
  const { result, labels } = await scripted(wf, {
    Clerk: [[/^Request$/, 'pay 400'], [/^Answered/, 'here it is'], [/^Answer$/, 'the invoice number is 7']],
    Manager: [[/^NotDecided/, 'the request has no invoice number'], [/^Question$/, 'which invoice?'], [/^InterimResult$/, 'on hold']],
  });
  assert.strictEqual(result.outcome, 'unresolved', `${result.error} | ${labels}`);
  assert.match(result.error, /no invoice number/);
});

test('B: a path of an honest branch that ends is unresolved, even when the branch can also loop back', { skip: !haveNuscr }, async () => {
  const wf = fixture('ndnest.json');
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  assert.ok(Object.keys(c.stopMarks || {}).length >= 1);
  const { result, labels } = await scripted(wf, {
    Supplier: [[/^Invoice$/, 'invoice 12, 400 EUR']],
    AP: [[/^NotDecided/, 'the amount differs from the order'], [/^AuditRequest$/, 'please check'], [/^InterimResult$/, 'payment on hold']],
    Auditor: [[/^CannotSettled/, 'escalated'], [/^Escalated$/, 'needs the CFO']],
  });
  assert.match(labels, /Escalated/);
  assert.strictEqual(result.outcome, 'unresolved', `${result.error} | ${labels}`);
  assert.match(result.error, /AP: the amount differs/);
  // the minimal case: the sent branch of a can_fail message ends inside "not decided"
  const min = compile({ workflow_name: 'x', steps: [L('L', [D('C', [['', []], ['', []]], {
    not_decided: [M('B', 'A', 'M', { can_fail: true, not_yet: [R('L')] })] })], 1)] });
  assert.ok(min.ok, min.errors);
  assert.match(min.source, /M\(content: String\) from B to A;[^}]*InterimResult/);
});

test('C: a not-decided branch left alone in the last round is chosen by the role, with its own reason', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'x', steps: [L('Out', [L('In', [M('A', 'B', 'Q'),
    D('B', [['inner', [M('B', 'A', 'R1'), R('In')]], ['done', [M('B', 'C', 'Fin')]]], { not_decided: false })], 1),
  D('C', [['again', [M('C', 'A', 'Again'), R('Out')]]])], 1), M('C', 'A', 'Report')] };
  const { s, result, sent, labels } = await scripted(wf, {
    A: [[/^Q$/, 'question']],
    B: [[/^Done/, 'done'], [/^Fin$/, 'final']],
    C: [[/^Again/, 'once more'], [/^NotDecided/, 'the figures still disagree'], [/^InterimResult$/, 'interim']],
  });
  const nd = sent.find((e) => /^NotDecided/.test(e.label));
  assert.ok(nd, labels);
  assert.ok(!nd.auto, 'the honest notice is the role\'s own answer');
  assert.strictEqual(nd.note, 'the figures still disagree');
  assert.strictEqual(result.outcome, 'unresolved', `${result.error} | ${labels}`);
  assert.match(result.error, /C: the figures still disagree/);
  assert.ok(s.turns.some((t) => t.role === 'C' && /NotDecided/.test(t.reply)));
});

test('D: generated loop names never take a name the workflow already uses', { skip: !haveNuscr }, async () => {
  const c = compile(fixture('loopnames.json'));
  await accepted(c);
  const recs = [...c.source.matchAll(/rec (\w+) \{/g)].map((m) => m[1]);
  assert.strictEqual(new Set(recs).size, recs.length, recs.join(', '));
  assert.deepStrictEqual(Object.values(c.bounds).sort(), [1, 2, 3]);
});

test('F: a workflow that expands too much is refused early, with the reason', () => {
  const t = Date.now();
  const c = compile(fixture('expands.json'));
  assert.strictEqual(c.ok, false);
  assert.match(c.errors.join(), /expands too much/);
  assert.match(c.errors.join(), /can_fail/);
  assert.ok(Date.now() - t < 5000, `took ${Date.now() - t} ms`);
});

// ---- review round 3

// whether the protocol has a complete path whose messages (notices left out) are `labels`,
// within the @max budgets
function admits(c, labels) {
  const want = labels.join(' ');
  const go = (st, k, rest, env, counts, sent) => {
    if (!want.startsWith(sent.join(' '))) return false;
    if (k >= st.length) {
      if (rest.length) { const [s2, k2, env2] = rest[0]; return go(s2, k2, rest.slice(1), env2, counts, sent); }
      return sent.join(' ') === want;
    }
    const s = st[k];
    if (s.t === 'msg') {
      const group = ((c.boundGroups || {})[s.label] || [s.label]).join(',');
      const used = (counts[group] || 0) + (c.bounds[s.label] > 0 ? 1 : 0);
      if (c.bounds[s.label] > 0 && used > c.bounds[s.label]) return false;
      return go(st, k + 1, rest, env, { ...counts, [group]: used }, c.notices[s.label] ? sent : [...sent, s.label]);
    }
    if (s.t === 'rec') {
      const rr = [[st, k + 1, env], ...rest]; const env2 = { ...env, [s.name]: { body: s.body, rest: rr } };
      env2[s.name].env = env2;
      return go(s.body, 0, rr, env2, counts, sent);
    }
    if (s.t === 'continue') { const r = env[s.name]; return go(r.body, 0, r.rest, r.env, counts, sent); }
    return s.branches.some((b) => go(b, 0, [[st, k + 1, env], ...rest], env, counts, sent));
  };
  return go(bounds.parseProtocol(c.source), 0, [], {}, {}, []);
}

test('a loop inside a loop, left only by repeating the outer loop, is bounded at the outer decision', { skip: !haveNuscr }, async () => {
  // the inner decision has no honest stop: the receipt is sent, or the vendor is reminded and the inner loop repeats
  for (const name of ['nestedback.json', 'nestedfix.json']) {
    for (const unroll of ['auto', 'inner', 'outer']) {
      const c = compile(fixture(name), null, { unroll });
      await accepted(c);
    }
  }
  const c = compile(fixture('nestedback.json'));
  assert.ok(admits(c, ['Claim', 'Remind', 'Receipt', 'Claim', 'Approve']));
  assert.ok(admits(c, ['Claim', 'Receipt', 'Claim', 'Receipt', 'Claim', 'Approve']));
  assert.ok(!admits(c, ['Claim', 'Receipt', 'Claim', 'Receipt', 'Claim', 'Receipt', 'Claim', 'Approve']), 'Review repeats at most twice');
});

test('when the outer loop ends only through an honest stop, its last round keeps the inner loop', { skip: !haveNuscr }, async () => {
  // L354 (max 1) holds L355 (max 1): send M357, then repeat L355 or L354; the last round still
  // allows M357 and one more round of L355 before the stop
  for (const unroll of ['inner', 'outer']) {
    const c = compile(fixture('outerstops.json'), null, { unroll });
    await accepted(c);
    assert.ok(admits(c, ['M357', 'M357', 'M357', 'InterimResult']), `${unroll}\n${c.source}`);
    assert.ok(!admits(c, ['M357', 'M357', 'M357', 'M357', 'M357', 'InterimResult']), unroll);
  }
});

test('a loop that repeats with no decision on the way is reported once', () => {
  const c = compile({ workflow_name: 'x', steps: [M('A', 'B', 'Start'), D('B', [['a', [M('B', 'A', 'P')]], ['b', [M('B', 'A', 'Q')]]]),
    L('Spin', [M('A', 'B', 'Ping'), R('Spin')])] });
  assert.strictEqual(c.ok, false);
  assert.deepStrictEqual(c.errors, ['loop Spin repeats with no decision on the way: it never ends']);
});

test('copies made by unrolling two different loops keep their own notices and budgets', { skip: !haveNuscr }, async () => {
  // Outer > Mid > Inner: a decision copied by Mid's last round and by Inner's unrolling inside
  // Mid's first round used to share one notice label, so the one-branch copy got the other's @max
  const two = compile(fixture('twounrolls.json'));
  await accepted(two);
  // in Outer's second round the inner loop still has its own budget
  for (const unroll of ['inner', 'outer']) {
    const c = compile(fixture('threeloops.json'), null, { unroll });
    await accepted(c);
    assert.ok(admits(c, ['Start', 'Ask', 'Restart', 'Ask', 'Try', 'Again', 'Try', 'Again', 'Try', 'Enough', 'Ask', 'Fin', 'Done']),
      `${unroll}\n${c.source}`);
  }
});
