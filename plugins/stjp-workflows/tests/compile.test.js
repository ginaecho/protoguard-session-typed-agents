'use strict';
// The workflow compiler (JSON -> nuScr in code), the global loop-bound check, and the runtime
// sending branch notices in code. The nuScr tests skip when nuScr is not installed.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const bounds = require('../lib/bounds');
const { compile, rolesOf } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const M = (from, to, label, content = '') => ({ message: { from, to, label, content } });
const D = (by, ...branches) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })) } });
const L = (name, steps, max) => ({ loop: { name, steps, ...(max ? { max } : {}) } });
const R = (name) => ({ repeat: name });
const haveNuscr = fs.existsSync(nuscr.livePath());

// review loop, then a final message to a role that appears only after the loop
const REVIEW = { workflow_name: 'Review', steps: [
  M('Author', 'Reviewer', 'Draft', 'the draft'),
  L('Rev', [D('Reviewer', ['the draft is good', [M('Reviewer', 'Author', 'Accept')]],
    ['changes are needed', [M('Reviewer', 'Author', 'Changes'), M('Author', 'Reviewer', 'Revised'), R('Rev')]])], 2),
  M('Author', 'Editor', 'Final', 'the accepted text'),
  M('Author', 'Archive', 'Store', 'the record'),
] };

test('roles come from the workflow when none are given', () => {
  assert.deepStrictEqual(rolesOf(REVIEW), ['Author', 'Reviewer', 'Editor', 'Archive']);
});

test('a loop limit lands on the business choice, past another role\'s "not yet"', () => {
  const wf = { workflow_name: 'Booking', steps: [M('Customer', 'Desk', 'Order'),
    L('Change', [D('Customer',
      ['the customer reschedules', [M('Customer', 'Desk', 'Reschedule'), M('Desk', 'Scheduler', 'SlotRequest'),
        { message: { from: 'Scheduler', to: 'Desk', label: 'NewSlot', content: 'the new slot', can_fail: true } }, R('Change')]],
      ['the customer keeps the slot', [M('Desk', 'Customer', 'Installed')]])], 2)] };
  const c = compile(wf);
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.match(c.source, /\/\/ @max CustomerReschedules 2/);
  assert.ok(!/@max NewSlotSent/.test(c.source), c.source);
  assert.deepStrictEqual(bounds.checkSource(c.source, c.bounds) || [], []);
});

test('a refusal does not remove a previously requested independent audit receipt', () => {
  const wf = { workflow_name: 'Audit', result: { to: 'Store' }, steps: [
    M('Store', 'Depot', 'AuditRequest'), M('Store', 'Analyst', 'Request'),
    D('Analyst', ['approved', [M('Analyst', 'Depot', 'Approved')]],
      ['refused', [M('Analyst', 'Store', 'Refusal')]]),
    M('Depot', 'Store', 'AuditReceipt'),
  ] };
  const c = compile(wf, undefined, { redo: false });
  assert.ok(c.ok, (c.errors || []).join('\n'));
  const refused = c.source.slice(c.source.indexOf('Refusal('));
  assert.match(refused.slice(0, refused.indexOf('}')), /AuditReceipt\(/);
});

test('the compiler puts everything in tail form, tells uninformed roles, and bounds the repeat', () => {
  const c = compile(REVIEW);
  assert.ok(c.ok, c.errors);
  assert.ok(!/}\s*\n\s*Final/.test(c.source), 'nothing may follow a choice or loop');
  assert.strictEqual(Object.keys(c.bounds).length, 1);
  assert.strictEqual(Object.values(c.bounds)[0], 2);                       // loop max
  assert.ok(Object.values(c.notices).every((n) => n.by === 'Reviewer'));
  assert.ok(Object.keys(c.notices).length >= 2);                           // Editor and Archive learn each branch
  assert.strictEqual(c.descriptions.Draft, 'the draft');
  assert.deepStrictEqual(bounds.checkSource(c.source, bounds.parseBounds(c.source)), []);
});

test('workflow problems are reported, not compiled', () => {
  assert.match(compile({ steps: [M('A', 'B', 'X'), M('A', 'A', 'Y')] }).errors.join(), /A sends to itself/);
  assert.match(compile({ steps: [M('A', 'B', 'X')] }, ['A', 'C']).errors.join(), /unknown role B/);
  assert.match(compile({ steps: [L('Z', [M('A', 'B', 'Tick'), R('Z')])] }).errors.join(), /never ends/);
  assert.match(compile({ steps: [M('A', 'B', 'X'), R('Q')] }).errors.join(), /repeat Q outside/);
  assert.match(compile({ steps: [L('Z', [M('A', 'B', 'X')], 99)] }).errors.join(), /max must be/);
});

test('the global bound check rejects an unbounded branch the per-role check accepts', () => {
  const src = `global protocol U(role A, role B) {
  rec L {
    choice at A {
      // @max Retry 3
      Retry(note: String) from A to B; continue L;
    } or {
      Again(note: String) from A to B; continue L;
    } or {
      Stop(note: String) from A to B;
    }
  }
}`;
  assert.match(bounds.checkSource(src, bounds.parseBounds(src)).join(), /loop L can repeat without a bounded message/);
  const stuck = 'global protocol F(role A, role B) { rec L { choice at A { // @max X 2\n X() from A to B; continue L; } or { // @max Y 2\n Y() from A to B; continue L; } } }';
  assert.match(bounds.checkSource(stuck, bounds.parseBounds(stuck)).join(), /every branch of the choice at A/);
  assert.strictEqual(bounds.checkSource('global protocol G(role A, role B) { do Sub(A, B); }', {}), null);
});

test('nuScr accepts compiled workflows, including a loop continued from an inner loop', { skip: !haveNuscr }, async () => {
  const nested = { workflow_name: 'Nested', steps: [
    L('Outer', [M('A', 'B', 'Task'),
      L('Inner', [M('B', 'C', 'Try'), D('C', ['fail', [M('C', 'B', 'Fail'), R('Inner')]], ['pass', [M('C', 'B', 'Pass')]])]),
      D('A', ['more', [M('A', 'B', 'More'), R('Outer')]], ['stop', [M('A', 'B', 'Stop')]])]),
  ] };
  for (const wf of [REVIEW, nested]) {
    const c = compile(wf);
    assert.ok(c.ok, c.errors);
    const r = await nuscr.check(c.source);
    assert.ok(r.ok, `${wf.workflow_name}: ${r.error}`);
  }
});

test('the runtime sends branch notices in code: one LLM call per decision', { skip: !haveNuscr }, async () => {
  const c = compile(REVIEW);
  const r = await nuscr.check(c.source);
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 'review' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions } });
  const accept = Object.keys(c.notices).find((l) => c.notices[l].when === 'the draft is good');
  const editor = Object.entries(c.notices).filter(([, n]) => n.when === 'the draft is good').map(([l]) => l);
  const reply = (to, label, payload = 'x') => JSON.stringify({ to, label, payload });
  // the Reviewer's first notice goes to whichever role comes first; find it from the EFSM
  const firstTo = s.efsms.Reviewer.transitions.find((t) => t.dir === 'send' && t.label === accept).peer;
  const backend = await createBackend({ backend: 'fake', replies: {
    Author: [reply('Reviewer', 'Draft', 'v1'), reply('Editor', 'Final', 'text'), reply('Archive', 'Store', 'rec')],
    Reviewer: [reply(firstTo, accept, 'looks good'), reply('Author', 'Accept', 'ok')],
  } });
  const result = await runtime.run({ session: s, backend });
  assert.strictEqual(result.outcome, 'complete', result.error);
  assert.strictEqual(result.usage.Reviewer.calls, 2);                     // the decision and Accept only
  assert.ok(s.log.some((e) => e.kind === 'send' && e.auto && editor.includes(e.label)), JSON.stringify(c.notices));
});

test('a retry loop inside an outer loop is unrolled, not the outer loop, when that is smaller', () => {
  const wf = { workflow_name: 'Entries', steps: [
    L('Entries', [M('A', 'B', 'Entry'),
      L('Check', [M('B', 'C', 'Claim'), D('C', ['wrong', [M('C', 'B', 'Wrong'), R('Check')]], ['right', [M('C', 'B', 'Right')]])]),
      D('A', ['more entries', [M('A', 'B', 'Next'), R('Entries')]], ['done', [M('A', 'B', 'Done'), M('B', 'C', 'Report')]])]),
  ] };
  const c = compile(wf);
  assert.ok(c.ok, c.errors);
  assert.match(c.notes.join(), /inner loop\(s\) unrolled/);
  assert.match(c.source, /rec Entries/);                                   // the outer loop stays a loop
  assert.ok(!/rec Check/.test(c.source));
});

test('a role gets its part of the workflow when its nuScr projection blows up', () => {
  const rp = require('../lib/role-prompts');
  const { roleView } = require('../lib/compile');
  const view = roleView(REVIEW, 'Editor');
  assert.match(view, /receive Final from Author: the accepted text/);
  assert.ok(!/Draft/.test(view));                                           // only the role's own messages
  const big = 'x'.repeat(rp.CONTRACT_BLOWUP_CHARS + 1);
  assert.strictEqual(rp.contract({ projections: { Editor: big }, views: { Editor: view } }, 'Editor').text, view);
  assert.strictEqual(rp.contract({ projections: { Editor: 'small' }, views: { Editor: view } }, 'Editor').text, 'small');
});

// C hands its part over before a review loop it takes no part in: nuScr projects that loop to end for
// C, so the light form tells C nothing about the loop's choices; today's form tells C every choice
test('a role that takes no part in a loop gets no branch notices from it (light form)', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'light', steps: [
    M('A', 'B', 'Start'), M('B', 'C', 'Data'), M('C', 'B', 'Figures'),
    L('Review', [M('B', 'D', 'Draft'),
      D('D', ['approved', [M('D', 'E', 'Final')]], ['revise', [M('D', 'B', 'Fix'), R('Review')]])])] };
  const toC = (src) => (src.match(/\(note: String\) from \w+ to C;/g) || []).length;
  const light = compile(wf); const today = compile(wf, null, { light: false });
  assert.ok(light.ok && today.ok);
  assert.strictEqual(toC(light.source), 0);
  assert.ok(toC(today.source) > 0);
  for (const c of [light, today]) {
    const r = await nuscr.check(c.source);
    assert.ok(r.ok, r.error);
    assert.deepStrictEqual(bounds.checkSource(c.source, c.bounds) || [], []);
  }
});

test('"exhausted": the last allowed round has its own outcome instead of the repeating branch', () => {
  const wf = { workflow_name: 'Vote', steps: [{ message: { from: 'A', to: 'B', label: 'Request', content: 'r' } },
    { loop: { name: 'V', max: 2, exhausted: [{ message: { from: 'B', to: 'A', label: 'Refused', content: 'no rounds left' } }], steps: [
      { decision: { by: 'B', not_decided: false, branches: [
        { when: 'approved', steps: [{ message: { from: 'B', to: 'A', label: 'Approved', content: 'ok' } }] },
        { when: 'rejected', steps: [{ message: { from: 'B', to: 'A', label: 'Revise', content: 'revise' } },
          { message: { from: 'A', to: 'B', label: 'Revised', content: 'r2' } }, { repeat: 'V' }] }] } }] } }] };
  const c = require('../lib/compile.js').compile(wf, ['A', 'B']);
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.strictEqual((c.source.match(/Revise\(/g) || []).length, 2, 'two revision rounds');
  assert.strictEqual((c.source.match(/Refused\(/g) || []).length, 1, 'refused only in the last round');
  assert.ok(!/@max/.test(c.source) && !/rec /.test(c.source), 'the bound is structural');
  const bad = require('../lib/compile.js').compile({ steps: [{ loop: { name: 'V', max: 9, exhausted: [], steps: [] } }] }, ['A', 'B']);
  assert.ok(!bad.ok && /max/.test(bad.errors[0]));
});

test('"max": "unbounded": no cap in the protocol, the checks accept it, the runtime never exhausts it', () => {
  const wf = { workflow_name: 'Talk', steps: [{ message: { from: 'A', to: 'B', label: 'Offer', content: 'o' } },
    { loop: { name: 'T', max: 'unbounded', steps: [{ decision: { by: 'B', branches: [
      { when: 'accept', steps: [{ message: { from: 'B', to: 'A', label: 'Accepted', content: 'ok' } }] },
      { when: 'counter', steps: [{ message: { from: 'B', to: 'A', label: 'Counter', content: 'c' } },
        { message: { from: 'A', to: 'B', label: 'NewOffer', content: 'n' } }, { repeat: 'T' }] }] } }] } }] };
  const c = require('../lib/compile.js').compile(wf, ['A', 'B']);
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.ok(/\/\/ @unbounded \w+/.test(c.source) && !/@max/.test(c.source));
  const bounds = require('../lib/bounds.js');
  const b = bounds.parseBounds(c.source);
  assert.ok(Object.values(b).every((x) => x === Infinity));
  assert.deepStrictEqual(bounds.checkSource(c.source, b), []);
  assert.strictEqual(bounds.exhausted({ bounds: b, log: Array.from({ length: 50 }, () => ({ kind: 'send', label: Object.keys(b)[0] })) }, Object.keys(b)[0]), false);
});

// an unbounded revision loop restarted from inside an unbounded clarification loop: neither can be
// unrolled, so the outer one is rotated into the inner one (the same runs, no crossing continue)
test('an unbounded loop restarted from inside an unbounded inner loop is rotated', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'Docs', steps: [
    L('Draft', [M('Writer', 'Reviewer', 'Submission'),
      L('Ask', [D('Reviewer', ['the text is clear', [M('Reviewer', 'Writer', 'Approved'), M('Writer', 'Lead', 'Publish')]],
        ['a question', [M('Reviewer', 'Writer', 'Question'), M('Writer', 'Reviewer', 'Answer'), R('Ask')]],
        ['a rewrite is needed', [M('Reviewer', 'Writer', 'Rewrite'), R('Draft')]])], 'unbounded')], 'unbounded')] };
  const c = compile(wf);
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.match(c.notes.join(), /rotated/);
  assert.ok(!/rec Draft/.test(c.source) && /rec Ask/.test(c.source));
  assert.strictEqual((c.source.match(/Submission\(/g) || []).length, 2, 'the first submission and the one after a rewrite');
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
  assert.deepStrictEqual(bounds.checkSource(c.source, c.bounds) || [], []);
});

// "the Customer may reschedule at most twice": the limit is on the Customer's choice, not on the
// scheduler's "slot reserved" that can still answer "not yet" after it
test('a loop limit lands on the business choice, past another role\'s "not yet"', () => {
  const wf = { workflow_name: 'Booking', steps: [M('Customer', 'Desk', 'Order'),
    L('Change', [D('Customer',
      ['the customer reschedules', [M('Customer', 'Desk', 'Reschedule'), M('Desk', 'Scheduler', 'SlotRequest'),
        { message: { from: 'Scheduler', to: 'Desk', label: 'NewSlot', content: 'the new slot', can_fail: true } }, R('Change')]],
      ['the customer keeps the slot', [M('Desk', 'Customer', 'Installed')]])], 2)] };
  const c = compile(wf);
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.match(c.source, /\/\/ @max CustomerReschedules 2/);
  assert.ok(!/@max NewSlotSent/.test(c.source), c.source);
  assert.deepStrictEqual(bounds.checkSource(c.source, c.bounds) || [], []);
});

// "at most two replacement requests; then the claim is refused": the last round refuses at the
// Verifier's "disputed" branch, without a third request
test('"exhausted" replaces the outermost branch that only goes back', () => {
  const wf = { workflow_name: 'Claim', steps: [M('Claimant', 'Verifier', 'Proofs'),
    { loop: { name: 'Check', max: 2, exhausted: [M('Verifier', 'Claimant', 'Refusal')], steps: [
      D('Verifier', ['the proofs are accepted', [M('Verifier', 'Claimant', 'Accepted')]],
        ['the proofs are disputed', [M('Verifier', 'Claimant', 'ReplacementRequest'), M('Claimant', 'Verifier', 'Replacement'), R('Check')]])] } }] };
  // the shape of the protocol without the redo copies (a "not decided" re-check copies the rest of the loop); with
  // the defaults it compiles too
  assert.ok(compile(wf).ok);
  const c = compile(wf, undefined, { redo: false });
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.strictEqual((c.source.match(/ReplacementRequest\(/g) || []).length, 2, 'two requests, not three');
  assert.strictEqual((c.source.match(/Refusal\(/g) || []).length, 1);
  assert.match(c.source, /NoRoundLeft/);
});

// a refusal branch that falls through to the fulfilment steps after the decision ends at the refusal
test('a branch that gives the final refusal ends there, instead of running the other outcome\'s steps', () => {
  const wf = { workflow_name: 'Restock', steps: [M('Store', 'Analyst', 'Request'),
    D('Analyst', ['the request is within the forecast', [M('Analyst', 'Depot', 'Approved')]],
      ['the request is above the forecast', [M('Analyst', 'Store', 'Refusal')]]),
    M('Depot', 'Truck', 'LoadList'), M('Truck', 'Store', 'Delivered')] };
  // the shape of the protocol without the redo copies (a "not decided" re-check copies the rest of the loop); with
  // the defaults it compiles too
  assert.ok(compile(wf).ok);
  const c = compile(wf, undefined, { redo: false });
  assert.ok(c.ok, (c.errors || []).join('\n'));
  assert.match(c.notes.join(), /ends after Refusal/);
  const tail = c.source.slice(c.source.indexOf('Refusal('));
  assert.ok(!/LoadList\(/.test(tail.slice(0, tail.indexOf('}'))), c.source);
  assert.strictEqual((c.source.match(/LoadList\(/g) || []).length, 1);
});

// {"end": true} ends a branch, also at the end of a loop's exhausted steps
test('{"end": true} as the last step of a branch or of "exhausted" ends the process there', () => {
  const wf = { workflow_name: 'Fix', steps: [M('Lead', 'Coder', 'Task'),
    { loop: { name: 'Verify', max: 1, exhausted: [M('Verifier', 'Lead', 'FixFailed'), { end: true }], steps: [
      M('Coder', 'Verifier', 'Patch'),
      D('Verifier', ['the patch passes', [M('Verifier', 'Lead', 'Passed')]], ['the patch fails', [M('Verifier', 'Coder', 'Failed'), R('Verify')]])] } },
    D('Lead', ['merge', [M('Lead', 'Maintainer', 'Merge')]], ['drop', [M('Lead', 'Maintainer', 'Dropped'), { end: true }]]),
    M('Maintainer', 'Lead', 'Released')] };
  // the shape of the protocol without the redo copies (a "not decided" re-check copies the rest of the loop); with
  // the defaults it compiles too
  assert.ok(compile(wf).ok);
  const c = compile(wf, undefined, { redo: false });
  assert.ok(c.ok, (c.errors || []).join('\n'));
  const after = (l) => c.source.slice(c.source.indexOf(`${l}(`)).split('}')[0];
  assert.ok(!/Merge\(|Released\(/.test(after('FixFailed')), c.source);
  assert.ok(!/Released\(/.test(after('Dropped')), c.source);
  assert.strictEqual((c.source.match(/Released\(/g) || []).length, (c.source.match(/Merge\(/g) || []).length);
});

test('the compiler keeps a step\'s own fields (a step "id") when it rewrites loops, messages and decisions', () => {
  const wf = { workflow_name: 'Ids', steps: [
    { id: 'Ask', message: { from: 'A', to: 'B', label: 'Ask' } },
    { id: 'Judge', decision: { by: 'B', branches: [
      { when: 'yes', steps: [{ id: 'Yes', message: { from: 'B', to: 'A', label: 'Yes' } }] },
      { when: 'no', steps: [{ id: 'No', message: { from: 'B', to: 'A', label: 'No' } }, { end: true }] }] } },
    { id: 'Done', message: { from: 'A', to: 'B', label: 'Done' } }] };
  const c = compile(wf, undefined, { redo: false });
  assert.ok(c.ok, (c.errors || []).join('\n'));
  const ids = [];
  (function walk(steps) { for (const s of steps || []) { if (s.id) ids.push(s.id); if (s.decision) for (const b of s.decision.branches || []) walk(b.steps); if (s.loop) walk(s.loop.steps); } })(c.workflow.steps);
  for (const id of ['Ask', 'Judge', 'Yes', 'No', 'Done']) assert.ok(ids.includes(id), `${id} lost: ${ids.join(', ')}`);
});
