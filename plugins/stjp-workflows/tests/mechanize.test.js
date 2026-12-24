'use strict';
process.env.STJP_REDO = '0';   // these tests script the plain honest stop; the bounded redo (on by default) is tested in redo.test.js
// What the compiler adds by itself: the repair of a broken rule, "not yet" by default and the
// re-check of an undecided decision. The nuScr tests skip when nuScr is not installed.
const fs = require('fs');
const test = require('node:test');
const assert = require('node:assert');
const bounds = require('../lib/bounds');
const { compile, resultOf } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, extra = {}) => ({ message: { from, to, label, content: '', ...extra } });
const D = (by, branches, extra = {}) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })), ...extra } });
const L = (name, steps, max) => ({ loop: { name, steps, ...(max ? { max } : {}) } });
const R = (name) => ({ repeat: name });

async function accepted(c) {
  assert.ok(c.ok, c.errors);
  if (!haveNuscr) return null;
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, `${r.error}\n${c.source}`);
  assert.deepStrictEqual(bounds.checkSource(c.source, c.bounds), []);
  return r;
}
const repair = (wf, rules) => compile({ ...wf, rules }, null, { requireRules: true, repairRules: true });

// Procurement may treat a quote as clear and skip clarification
const OPTIONAL = { workflow_name: 'Quotes', steps: [
  M('Procurement', 'Supplier', 'RequestQuote'),
  M('Supplier', 'Procurement', 'Quote'),
  D('Procurement', [['quote is clear', []], ['quote is unclear', [M('Procurement', 'Supplier', 'Clarify'), M('Supplier', 'Procurement', 'RevisedQuote')]]]),
  M('Procurement', 'Supplier', 'PurchaseOrder'),
  M('Supplier', 'Procurement', 'Delivery'),
] };
const CLASSIFY = { workflow_name: 'Classify', steps: [
  M('Fetcher', 'Analyst', 'Figures'),
  D('Analyst', [['high', [M('Analyst', 'Auditor', 'AuditRequest'), M('Auditor', 'Analyst', 'AuditFindings'), M('Analyst', 'Writer', 'High')]],
    ['standard', [M('Analyst', 'Writer', 'Standard')]]]),
  M('Writer', 'Fetcher', 'Report'),
] };

test('repair: a "must" step skipped in one branch is added at the end of that branch', async () => {
  const rule = { rule: 'obtain a revised quote before award', enforced_by: ['RevisedQuote'] };
  const c = repair(OPTIONAL, [rule]);
  await accepted(c);
  assert.strictEqual(c.repaired.length, 1);
  assert.strictEqual(c.repaired[0].label, 'RevisedQuote');
  assert.match(c.repaired[0].where, /at the end of branch "quote is clear" of the decision by Procurement/);
  const clear = c.workflow.steps[2].decision.branches[0].steps;
  assert.deepStrictEqual(clear.map((s) => [s.message.from, s.message.to, s.message.label]), [['Supplier', 'Procurement', 'RevisedQuote']]);
  assert.strictEqual(OPTIONAL.steps[2].decision.branches[0].steps.length, 0, 'the caller\'s JSON is not changed');
  // without the option the rule is still rejected, as before
  assert.match(compile({ ...OPTIONAL, rules: [rule] }, null, { requireRules: true }).errors.join(), /not enforced/);
});

test('repair: "before" inside a loop puts the step right before Y, in its branch', async () => {
  const wf = { workflow_name: 'Review', steps: [L('Rev', [M('A', 'B', 'Draft'),
    D('B', [['revise', [M('B', 'A', 'Notes'), R('Rev')]], ['ok', [M('B', 'A', 'Approve')]]])], 2)] };
  const c = repair(wf, [{ rule: 'notes are logged', enforced_by: ['Notes'], before: 'Approve' }]);
  await accepted(c);
  // "before": right before Approve, in the branch that sends it
  assert.match(c.repaired[0].where, /right before Approve/);
  assert.deepStrictEqual(c.workflow.steps[0].loop.steps[1].decision.branches[1].steps.map((s) => s.message.label), ['Notes', 'Approve']);
});

test('repair: "after X" adds the step right after X; "before Y" right before Y', async () => {
  const wf = { workflow_name: 'Audit', steps: [M('A', 'B', 'Request'),
    D('B', [['audit', [M('B', 'C', 'Audit'), D('C', [['found', [M('C', 'B', 'Findings')]], ['nothing', [M('C', 'B', 'Clean')]]])]],
      ['skip', [M('B', 'C', 'Skip')]]]),
    M('B', 'A', 'Report')] };
  const after = repair(wf, [{ rule: 'an audit has findings', enforced_by: ['Findings'], after: 'Audit' }]);
  await accepted(after);
  assert.match(after.repaired[0].where, /right after Audit/);
  assert.deepStrictEqual(after.workflow.steps[1].decision.branches[0].steps.slice(0, 2).map((s) => s.message.label), ['Audit', 'Findings']);
  // a copy right before Report is written in order, but the Writer would not hear of AuditFindings
  // first, so the run could still send Report before it: the causal order check refuses it
  const before = repair(CLASSIFY, [{ rule: 'audit before the report', enforced_by: ['AuditFindings'], before: 'Report' }]);
  assert.strictEqual(before.ok, false);
  assert.match(before.errors.join(' '), /can be broken at run time: Writer can send Report before it hears of AuditFindings/);
});

test('repair: several rules are mended one by one and all checked again', async () => {
  const c = repair(OPTIONAL, [{ rule: 'revised quote', enforced_by: ['RevisedQuote'] },
    { rule: 'clarify before ordering', enforced_by: ['Clarify'], before: 'PurchaseOrder' }]);
  await accepted(c);
  assert.strictEqual(c.repaired.length, 2);
});

test('repair: a label that is not a message of the workflow is still rejected; honest stops are left alone', () => {
  const c = repair(OPTIONAL, [{ rule: 'x', enforced_by: ['Nope'] }]);
  assert.strictEqual(c.ok, false);
  assert.match(c.errors.join(), /Nope is not a message/);
  // every path that ends through "not decided" is exempt: nothing to add there
  const ok = repair(OPTIONAL, [{ rule: 'deliver', enforced_by: ['Delivery'] }]);
  assert.ok(ok.ok, ok.errors);
  assert.deepStrictEqual(ok.repaired, []);
  const rep = repair(OPTIONAL, [{ rule: 'revised quote', enforced_by: ['RevisedQuote'] }]);
  assert.ok(rep.workflow.steps.every((s) => !s.decision || s.decision.not_decided === undefined), 'no step goes into a stop');
  // "before" with the step only after Y: a copy goes right before Y
  const late = repair({ workflow_name: 'x', steps: [M('A', 'B', 'Y'), M('B', 'A', 'E')] },
    [{ rule: 'E first', enforced_by: ['E'], before: 'Y' }]);
  assert.ok(late.ok, late.errors);
  assert.deepStrictEqual(late.workflow.steps.map((s) => s.message.label), ['E', 'Y', 'E']);
});

// the approve branch ends with Done to the Requester; the reject branch logs. A copy of Log at
// the end of the approve branch would make Clerk -> Approver the last message
const LOGGED = { workflow_name: 'Logged', steps: [M('Requester', 'Approver', 'Request'),
  D('Approver', [['approve', [M('Approver', 'Clerk', 'Order'), M('Clerk', 'Requester', 'Done')]],
    ['reject', [M('Approver', 'Clerk', 'Cancel'), M('Clerk', 'Approver', 'Log'), M('Approver', 'Requester', 'Rejected')]]])] };

test('repair never changes who receives the final result', async () => {
  const c = repair(LOGGED, [{ rule: 'The Clerk must log every request.', enforced_by: ['Log'] }]);
  await accepted(c);
  assert.strictEqual(c.repaired.length, 1);
  assert.deepStrictEqual(resultOf(c.workflow), { from: 'Clerk', to: 'Requester' });
  // the interim result of the "not decided" stop still goes to the Requester
  assert.match(c.source, /InterimResult\(content: String\) from Clerk to Requester;/);
  assert.doesNotMatch(c.source, /InterimResult\(content: String\) from Clerk to Approver;/);
  // a result the workflow names is kept as it is
  const named = repair({ ...LOGGED, result: { from: 'Approver', to: 'Requester' } }, [{ rule: 'log', enforced_by: ['Log'] }]);
  assert.deepStrictEqual(resultOf(named.workflow), { from: 'Approver', to: 'Requester' });
});

test('repair: a copy keeps can_fail, and its "not yet" steps only where their repeat is valid', async () => {
  // Approval can fail; the small branch pays without it
  const pay = repair({ workflow_name: 'Pay', steps: [M('R', 'P', 'Req'),
    D('P', [['big', [M('M', 'P', 'Approval', { can_fail: true }), M('P', 'R', 'Pay')]], ['small', [M('P', 'R', 'Pay')]]])] },
  [{ rule: 'Payment must never be released before approval', enforced_by: ['Approval'], before: 'Pay' }]);
  await accepted(pay);
  assert.strictEqual(pay.workflow.steps[1].decision.branches[1].steps[0].message.can_fail, true);
  assert.match(pay.source, /ApprovalNotYet2\(note: String\) from M to/);
  // Check can fail; "not yet" waits and repeats the loop. A copy inside the loop keeps that;
  // a copy after the loop (where "repeat Review" is not valid) keeps can_fail only
  const CHECKED = { workflow_name: 'Checked', steps: [L('Review', [M('W', 'E', 'Draft'),
    D('E', [['ok', [M('E', 'W', 'Check', { can_fail: true, not_yet: [M('E', 'W', 'Hold'), R('Review')] })]],
      ['skip', [M('E', 'W', 'Skip')]], ['redo', [M('E', 'W', 'Redo'), R('Review')]]], { not_decided: false })], 2),
  M('W', 'P', 'Publish')] };
  const inside = repair(CHECKED, [{ rule: 'every draft is checked', enforced_by: ['Check'] }]);
  await accepted(inside);
  assert.match(inside.repaired[0].where, /at the end of branch "skip"/);
  const copy = inside.workflow.steps[0].loop.steps[1].decision.branches[1].steps[1].message;
  assert.strictEqual(copy.can_fail, true);
  assert.deepStrictEqual(copy.not_yet.map((s) => s.message ? s.message.label : `repeat ${s.repeat}`), ['Hold', 'repeat Review']);
  // a copy of Check after Publish is written in order, but its sender E never hears of Publish:
  // the causal order check refuses it
  const after = repair(CHECKED, [{ rule: 'checked again once published', enforced_by: ['Check'], after: 'Publish' }]);
  assert.strictEqual(after.ok, false);
  assert.match(after.errors.join(' '), /can be broken at run time: after Publish, Check can be sent by a role that has not heard of Publish/);
});

test('repair: the rules that can be mended are; only the ones still broken are reported, with why', async () => {
  const c = repair(LOGGED, [{ rule: 'The Clerk must log every request.', enforced_by: ['Log'] },
    { rule: 'Audit must happen', enforced_by: ['Audit'] }]);
  assert.strictEqual(c.ok, false);
  assert.strictEqual(c.errors.length, 2);
  assert.match(c.errors[0], /^rule 2 \("Audit must happen"\): Audit is not a message of this workflow/);
  assert.match(c.errors[1], /The compiler mends the other 1 broken rule\(s\) itself; fix only the rule\(s\) above/);
  // two rules that each need the other's step again: stopped, with the reason, added steps marked
  const ping = repair({ workflow_name: 'P', steps: [M('A', 'B', 'Ping'), M('B', 'A', 'Pong')] },
    [{ rule: 'Ping after Pong', enforced_by: ['Ping'], after: 'Pong' }, { rule: 'Pong after Ping', enforced_by: ['Pong'], after: 'Ping' }]);
  assert.strictEqual(ping.ok, false);
  assert.match(ping.errors[0], /Ping \(added\) > Pong \(added\)/);
  assert.match(ping.errors[0], /The compiler could not add the step itself: the compiler stopped after adding 20 steps/);
});

const notYets = (c) => Object.values(c.notices).filter((n) => n.kind === 'not_yet').map((n) => n.branch.replace(/NotYet.*$/, ''));

test('not yet by default: a message whose sender has received something may answer <Label>NotYet', async () => {
  const wf = { workflow_name: 'Chain', steps: [M('A', 'B', 'Req'), M('B', 'C', 'Work'), M('C', 'A', 'Done', { not_yet: false })] };
  const on = compile(wf, null, { autoNotYet: true });
  await accepted(on);
  // A has received nothing before Req; C's Done says "not_yet": false
  assert.deepStrictEqual([...new Set(notYets(on))], ['Work']);
  assert.match(on.source, /InterimResult/);
  assert.deepStrictEqual(notYets(compile(wf, null, { autoNotYet: false })), []);
  assert.deepStrictEqual(notYets(compile({ ...wf, steps: [wf.steps[0], M('B', 'C', 'Work', { can_fail: false }), wf.steps[2]] },
    null, { autoNotYet: true })), []);
});

test('not yet by default: in a loop, a message after a repeat counts what came in the last round', async () => {
  const wf = { workflow_name: 'Rounds', steps: [L('Rev', [M('A', 'B', 'Draft', { not_yet: false }),
    D('B', [['revise', [M('B', 'A', 'Notes', { not_yet: false }), R('Rev')]], ['ok', [M('B', 'C', 'Approve', { not_yet: false })]]])], 2),
  M('C', 'A', 'Publish')] };
  const c = compile(wf, null, { autoNotYet: true });
  await accepted(c);
  assert.deepStrictEqual([...new Set(notYets(c))], ['Publish']);
  // without "not_yet": false, A's Draft may answer DraftNotYet: A got Notes in the round before
  const open = compile({ ...wf, steps: [L('Rev', [M('A', 'B', 'Draft'), wf.steps[0].loop.steps[1]], 2), wf.steps[1]] }, null, { autoNotYet: true });
  await accepted(open);
  assert.ok(notYets(open).includes('Draft'));
});

test('not yet by default: a loop whose only way out is an added "not yet" is still reported as never ending', () => {
  const wf = { workflow_name: 'x', steps: [M('C', 'A', 'Start'), L('Spin', [M('A', 'B', 'Ping'), M('B', 'A', 'Pong'), R('Spin')])] };
  const c = compile(wf, null, { autoNotYet: true });
  assert.strictEqual(c.ok, false);
  assert.match(c.errors.join(), /never ends/);
});

test('not yet by default: a repeat branch with an added "not yet" is still bounded', async () => {
  const wf = { workflow_name: 'x', steps: [M('C', 'A', 'Start'), L('Rev', [M('A', 'B', 'Draft', { not_yet: false }),
    D('B', [['revise', [M('B', 'A', 'Notes'), M('A', 'C', 'Log'), R('Rev')]], ['ok', [M('B', 'C', 'Approve', { not_yet: false })]]])], 2)] };
  const c = compile(wf, null, { autoNotYet: true });
  await accepted(c);
  assert.ok(Object.keys(c.bounds).length >= 1);
});

const reply = (to, label, payload = 'x') => JSON.stringify({ to, label, payload });
// a compiled workflow run by a scripted backend: each role answers with the first entry whose
// pattern matches a message it may send now; an entry marked 'once' is used up when it answers
async function scripted(wf, options, script) {
  const c = compile(wf, null, options);
  const r = await accepted(c);
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      boundGroups: c.boundGroups, notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks } });
  s.escape = true;
  const backend = { open: async (role) => ({
    ask: async () => {
      const allowed = engine.allowedSends(s, role);
      const list = script[role] || [];
      for (let i = 0; i < list.length; i++) {
        const [pattern, payload, once] = list[i];
        const a = allowed.find((x) => pattern.test(x.label));
        if (!a) continue;
        if (once) list.splice(i, 1);
        return { text: reply(a.to, a.label, payload), usage: { calls: 1 } };
      }
      return { text: 'no idea', usage: { calls: 1 } };
    },
    close: async () => {},
  }) };
  const result = await runtime.run({ session: s, backend });
  return { c, result, labels: s.log.filter((e) => e.kind === 'send').map((e) => e.label).join(' ') };
}

const FED = { workflow_name: 'Classify', steps: [
  M('Fetcher', 'Analyst', 'Figures', { content: 'the revenue figures' }),
  D('Analyst', [['high', [M('Analyst', 'Writer', 'High')]], ['standard', [M('Analyst', 'Writer', 'Standard')]]]),
  M('Writer', 'Fetcher', 'Report'),
] };

test('re-check: an undecided decision asks the feeder again once, then decides or stops', async () => {
  const c = compile(FED, null, { recheck: true });
  await accepted(c);
  // the program asks Fetcher again; Fetcher sends Figures again; Analyst decides once more
  assert.match(c.source, /RecheckFigures\(content: String\) from Analyst to Fetcher;\s*FiguresRechecked\(content: String\) from Fetcher to Analyst;\s*choice at Analyst/);
  assert.ok(c.relays.RecheckFigures);
  // one notice per branch (a bounded branch tells the other roles by an Info label of the same branch): the re-check,
  // the stop after it, and beside the re-check the fallback stop the runtime opens only when it does not fit
  const nd = Object.entries(c.notices).filter(([l, n]) => n.kind === 'not_decided' && l === n.branch).map(([, n]) => n);
  assert.deepStrictEqual(nd.map((n) => `${n.stop}${n.redo ? ':redo' : ''}${n.fallback ? ':fallback' : ''}`).sort(), ['false:redo', 'true', 'true:fallback']);
  assert.strictEqual((c.source.match(/RecheckFigures\(/g) || []).length, 1, 'one re-check only');
  // off: the decision's "not decided" ends the process, as before
  assert.doesNotMatch(compile(FED, null, { recheck: false }).source, /Recheck/);
});

test('re-check: kept out where there is no feeding message, or the workflow says what "not decided" does', () => {
  const first = { workflow_name: 'x', steps: [D('A', [['yes', [M('A', 'B', 'Yes')]], ['no', [M('A', 'B', 'No')]]])] };
  assert.doesNotMatch(compile(first, null, { recheck: true }).source, /Recheck/);
  const own = { ...FED, steps: [FED.steps[0], { decision: { ...FED.steps[1].decision, not_decided: false } }, FED.steps[2]] };
  assert.doesNotMatch(compile(own, null, { recheck: true }).source, /Recheck/);
  const list = { ...FED, steps: [FED.steps[0], { decision: { ...FED.steps[1].decision, not_decided: [M('Analyst', 'Writer', 'Escalate')] } }, FED.steps[2]] };
  assert.doesNotMatch(compile(list, null, { recheck: true }).source, /Recheck/);
  // two different feeders on two paths: one re-check per feeder (the runtime opens the one the ledger shows;
  // our test runs); before the redo this case had none
  const two = { workflow_name: 'x', steps: [D('C', [['a', [M('C', 'A', 'FromC')]], ['b', [M('C', 'B', 'Go'), M('B', 'A', 'FromB')]]]), D('A', [['yes', [M('A', 'B', 'Yes')]], ['no', [M('A', 'B', 'No')]]])] };
  const src = compile(two, null, { recheck: true }).source;
  assert.match(src, /RecheckFromC\(content: String\) from A to C;/);
  assert.match(src, /RecheckFromB\(content: String\) from A to B;/);
});

test('re-check, runtime: deciding after the re-check goes on normally', { skip: !haveNuscr }, async () => {
  const { result, labels } = await scripted(FED, { recheck: true }, {
    Fetcher: [[/^FiguresRechecked$/, 'revenue 400, checked'], [/^Figures$/, 'revenue 400?']],
    Analyst: [[/^NotDecided/, 'the revenue is unclear', 'once'], [/^High\d/, 'high'], [/^High$/, 'high revenue']],
    Writer: [[/^Report$/, 'the report'], [/^InterimResult$/, 'on hold']],
  });
  assert.strictEqual(result.outcome, 'complete', `${result.error} | ${labels}`);
  assert.match(labels, /NotDecided\d* RecheckFigures FiguresRechecked High\d+ High Report/);
});

test('re-check, runtime: still undecided after the re-check stops honestly (unresolved)', { skip: !haveNuscr }, async () => {
  const { result, labels } = await scripted(FED, { recheck: true }, {
    Fetcher: [[/^FiguresRechecked$/, 'revenue 400, checked'], [/^Figures$/, 'revenue 400?']],
    Analyst: [[/^NotDecided/, 'the revenue is unclear', 'once'], [/^NotDecided/, 'still unclear after the re-check']],
    Writer: [[/^Report$/, 'the report'], [/^InterimResult$/, 'on hold']],
  });
  assert.strictEqual(result.outcome, 'unresolved', `${result.error} | ${labels}`);
  assert.match(result.error, /still unclear after the re-check/);
  assert.match(labels, /RecheckFigures FiguresRechecked NotDecided\d* Unresolved InterimResult/);
});

test('re-check and rules: a path that decides after the re-check must keep the rules too', () => {
  const wf = { ...FED, rules: [{ rule: 'a report goes out', enforced_by: ['Report'] }] };
  const c = compile(wf, null, { recheck: true, requireRules: true });
  assert.ok(c.ok, c.errors);
  const skip = { ...FED, steps: [FED.steps[0], D('Analyst', [['high', [M('Analyst', 'Writer', 'High'), M('Writer', 'Fetcher', 'Report')]],
    ['standard', [M('Analyst', 'Writer', 'Standard')]]])], rules: [{ rule: 'a report goes out', enforced_by: ['Report'] }] };
  const bad = compile(skip, null, { recheck: true, requireRules: true });
  assert.strictEqual(bad.ok, false);
  // the repair puts it in the branch once; both askings of the decision share it
  const fixed = compile(skip, null, { recheck: true, requireRules: true, repairRules: true });
  assert.ok(fixed.ok, fixed.errors);
  assert.strictEqual(fixed.repaired.length, 1);
});
