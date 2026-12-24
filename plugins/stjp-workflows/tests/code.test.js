'use strict';
// stjp code-check / code-rewrite / code-confirm (lib/code-validate.js, lib/code-commands.js): a coding agent
// validates the interaction of a program in any language. The agent's part (the readings, the edits) is given here
// as files; every check and the write of the user's file are code.
const fs = require('fs');
const os = require('os');
const path = require('path');
const test = require('node:test');
const assert = require('node:assert');
const cv = require('../lib/code-validate');
const commands = require('../lib/commands');

const PY = ['import bus', '', 'async def intake(order):', '    await bus.send("Intake", "Reviewer", "ReviewRequest", order)', '    await bus.receive("Intake")', '',
  'async def reviewer():', '    order = await bus.receive("Reviewer")', '    if tax(order) < 100:', '        await bus.send("Reviewer", "Fulfilment", "ShipOrder", order)',
  '    else:', '        await bus.send("Reviewer", "Intake", "OrderRejected", "over the limit")', '',
  'async def fulfilment():', '    order = await bus.receive("Fulfilment")', '    await bus.send("Fulfilment", "Intake", "OrderCompleted", pack(order))', '',
  'def tax(order):', '    return round(order.total * 0.19, 2)', ''].join('\n');
const lineOf = (code, label) => code.split('\n').findIndex((l) => l.includes('.send(') && l.includes(`"${label}"`)) + 1;
const M = (code, from, to, label) => ({ message: { from, to, label, line: lineOf(code, label) } });
const reading = (code, extra = []) => ({ language: 'Python', workflow: { workflow_name: 'Orders', steps: [M(code, 'Intake', 'Reviewer', 'ReviewRequest'),
  { decision: { by: 'Reviewer', branches: [
    { when: 'within the limit', steps: [...extra.filter((m) => /Ship/.test(m.message.label)), M(code, 'Reviewer', 'Fulfilment', 'ShipOrder'), M(code, 'Fulfilment', 'Intake', 'OrderCompleted')] },
    { when: 'over the limit', end: true, steps: [...extra.filter((m) => /Rejected/.test(m.message.label)), M(code, 'Reviewer', 'Intake', 'OrderRejected')] }] } }] } });

function project(code = PY) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-code-'));
  process.env.STJP_PROJECT_DIR = dir;
  const file = path.join(dir, 'orders.py');
  fs.writeFileSync(file, code);
  const put = (name, value) => { const f = path.join(dir, name); fs.writeFileSync(f, JSON.stringify(value)); return f; };
  return { dir, file, put, text: (r) => r.lines.join('\n') };
}
// the edits an agent gives: each notice sent on a line of its own before the branch's first send
function editsFor(code, notices) {
  const before = (label) => lineOf(code, /Ship/.test(label) ? 'ShipOrder' : 'OrderRejected');
  return { edits: [...new Set(notices.map((n) => n.label))].map((label) => ({ insert_before: before(label),
    text: notices.filter((n) => n.label === label).map((n) => `        await bus.send("${n.by}", "${n.to}", "${n.label}")`).join('\n') })) };
}

test('calls: definitions and keywords are not sends', () => {
  assert.deepStrictEqual(cv.calls('    await bus.send("A", "B", "X")'), ['bus.send']);
  assert.deepStrictEqual(cv.calls('        public async Task Send(string sender, string receiver)'), []);
  assert.deepStrictEqual(cv.calls('    async def send(self, to, label):'), []);
  assert.deepStrictEqual(cv.calls('await this.ctx.SendMessage<Draft>(new Draft(x), target)'), ['ctx.SendMessage']);
});

test('mapping: a message the code does not send and a send the reading left out are both found', () => {
  assert.ok(cv.mapping(PY, reading(PY).workflow).ok);
  const missing = reading(PY).workflow; missing.steps[1].decision.branches[0].steps.pop();
  const m = cv.mapping(PY, missing);
  assert.ok(!m.ok);
  assert.deepStrictEqual(m.uncovered.map((u) => u.line), [lineOf(PY, 'OrderCompleted')]);
  for (const [line, why] of [[lineOf(PY, 'ShipOrder'), /neither this message nor its receiver/], [1, /makes no call that sends/], [undefined, /names no line/], ['4', /names no line/]]) {
    const invented = reading(PY).workflow;
    invented.steps.splice(1, 0, { message: { from: 'Intake', to: 'Auditor', label: 'AuditCopy', line } });
    const row = cv.mapping(PY, invented).rows.find((r) => r.label === 'AuditCopy');
    assert.match(row.problem, why);
  }
});

test('edits are applied by code and touch only the lines they name', () => {
  const code = 'a\nb\nc\nd';
  assert.strictEqual(cv.applyEdits(code, [{ insert_before: 1, text: 'x' }, { replace: [2, 3], text: 'y\nz\nw' }, { insert_before: 5, text: 'end' }]), 'x\na\ny\nz\nw\nd\nend');
  assert.strictEqual(cv.applyEdits(code, [{ insert_before: 3, text: 'x' }, { replace: [3, 3], text: 'C' }]), 'a\nb\nx\nC\nd');
  for (const [bad, why] of [[[{ replace: [2, 3], text: 'x' }, { replace: [3, 4], text: 'y' }], /overlap/], [[{ replace: [2, 3], text: 'x' }, { insert_before: 3, text: 'y' }], /overlap/],
    [[{ replace: [4, 5], text: 'x' }], /outside the code/], [[{ insert_before: 0, text: 'x' }], /outside the code/], [[{ insert_before: '2', text: 'x' }], /whole numbers/],
    [[{ text: 'x' }], /neither/], [[{ insert_before: 2 }], /no text/], [[], /no edits/]]) assert.throws(() => cv.applyEdits(code, bad), why);
});

test('shape: payloads, loop names, branch order and a final end do not matter; order and branches do', () => {
  const body = (steps) => cv.parse({ steps }).body;
  const A = { message: { from: 'A', to: 'B', label: 'Go' } }; const B = { message: { from: 'A', to: 'B', label: 'No' } }; const C = { message: { from: 'B', to: 'A', label: 'Done' } };
  const one = [{ decision: { by: 'A', branches: [{ when: 'x', steps: [A, C] }, { when: 'y', steps: [B], end: true }] } }];
  const same = [{ decision: { by: 'A', branches: [{ when: 'no', steps: [{ message: { ...B.message, content: 'c' } }] }, { when: 'yes', steps: [A, C], end: true }] } }];
  assert.deepStrictEqual(cv.difference(body(one), body(same)), []);
  assert.deepStrictEqual(cv.difference(body(one), body([{ decision: { by: 'A', branches: [{ when: 'x', steps: [A] }, { when: 'y', steps: [B, C] }] } }])),
    ['the same messages, but in a different order or in different branches']);
  assert.deepStrictEqual(cv.difference(body(one), body([A, C])), ['missing in the code: A -> B: No']);
  const loop = (name) => [{ loop: { name, steps: [{ decision: { by: 'A', branches: [{ when: 'x', steps: [A, { repeat: name }] }, { when: 'y', steps: [B] }] } }] } }];
  assert.deepStrictEqual(cv.difference(body(loop('L')), body(loop('Again'))), []);
});

test('the whole path: check, rewrite, second reading, and the file is written only with --write', () => {
  const p = project();
  const r1 = commands['code-check']({ _: [], file: p.file, reading: p.put('reading.json', reading(PY)) });
  assert.strictEqual(r1.code, 0, p.text(r1));
  assert.match(p.text(r1), /MATCHED: all 4 messages[\s\S]*REPAIRED by the ProtoGuard checker[\s\S]*Reviewer -> Intake: ReviewerChose/);
  const state = JSON.parse(fs.readFileSync(fs.readdirSync(path.join(p.dir, '.stjp', 'code')).map((d) => path.join(p.dir, '.stjp', 'code', d, 'state.json'))[0], 'utf8'));
  assert.ok(state.notices.length >= 2 && state.notices.every((n) => n.by === 'Reviewer' && n.to));
  const edits = editsFor(PY, state.notices);

  // a rewrite that changes an original send, or adds a send that is no notice, is refused
  const spoiled = { edits: [...edits.edits, { replace: [lineOf(PY, 'OrderCompleted'), lineOf(PY, 'OrderCompleted')], text: '    await bus.send("Fulfilment", "Intake", "Done", pack(order))' }] };
  const bad = commands['code-rewrite']({ _: [], file: p.file, edits: p.put('bad.json', spoiled) });
  assert.strictEqual(bad.code, 1);
  assert.match(p.text(bad), /an original send was changed or removed[\s\S]*a send was added that is not a notice/);
  assert.match(p.text(commands['code-rewrite']({ _: [], file: p.file, edits: p.put('none.json', { edits: [{ insert_before: 2, text: '# nothing' }] }) })), /is not sent by a line of its own/);
  assert.match(p.text(commands['code-confirm']({ _: [], file: p.file, write: true })), /no checked rewrite/);

  const r2 = commands['code-rewrite']({ _: [], file: p.file, edits: p.put('edits.json', edits) });
  assert.strictEqual(r2.code, 0, p.text(r2));
  const work = path.dirname(fs.readdirSync(path.join(p.dir, '.stjp', 'code')).map((d) => path.join(p.dir, '.stjp', 'code', d, 'candidate.py'))[0]);
  const candidate = fs.readFileSync(path.join(work, 'candidate.py'), 'utf8');
  const task = fs.readFileSync(path.join(work, 'readback-prompt.md'), 'utf8');
  assert.match(task, /Roles: Fulfilment, Intake, Reviewer/);
  const labels = /Messages: (.*)/.exec(task)[1].split(', ');
  assert.deepStrictEqual(labels, [...labels].sort(), 'the names are alphabetical: they say nothing about order');
  assert.ok(labels.includes('ShipOrder') && labels.some((l) => /^ReviewerChose/.test(l)) && !/decision|"when"|branch notice/.test(task.split('in this form')[0]));
  assert.strictEqual(fs.readFileSync(p.file, 'utf8'), PY, 'the file is untouched');
  assert.match(p.text(commands['code-confirm']({ _: [], file: p.file, write: true })), /NOT WRITTEN: the rewrite .* is not verified/);

  // a second reading that misses the notices, or puts them in the wrong branch, does not verify
  const noNotices = commands['code-confirm']({ _: [], file: p.file, reading: p.put('rb0.json', reading(candidate)) });
  assert.match(p.text(noNotices), /NOT VERIFIED: the second reading does not match the rewritten code line by line/);
  const sends = state.notices.map((n) => ({ message: { from: n.by, to: n.to, label: n.label,
    line: candidate.split('\n').findIndex((l) => l.includes(`"${n.to}", "${n.label}"`)) + 1 } }));
  const swapped = reading(candidate, sends);
  swapped.workflow.steps[1].decision.branches.forEach((b) => { b.steps = b.steps.filter((s) => !/Chose/.test(s.message.label)); });
  swapped.workflow.steps[1].decision.branches[0].steps.unshift(...sends.filter((s) => /Rejected/.test(s.message.label)));
  swapped.workflow.steps[1].decision.branches[1].steps.unshift(...sends.filter((s) => /Ship/.test(s.message.label)));
  const wrong = commands['code-confirm']({ _: [], file: p.file, reading: p.put('rb1.json', swapped) });
  assert.match(p.text(wrong), /NOT VERIFIED: the workflow read back from the rewritten code is not the accepted workflow/);
  assert.strictEqual(fs.readFileSync(p.file, 'utf8'), PY);

  const r3 = commands['code-confirm']({ _: [], file: p.file, reading: p.put('rb.json', reading(candidate, sends)) });
  assert.strictEqual(r3.code, 0, p.text(r3));
  assert.match(p.text(r3), /VERIFIED[\s\S]*not changed yet[\s\S]*\d+ \+ +await bus\.send\("Reviewer", "Intake", "ReviewerChose[\s\S]*ask whether to apply/);
  assert.strictEqual(fs.readFileSync(p.file, 'utf8'), PY, 'verified, but still not written');
  const r4 = commands['code-confirm']({ _: [], file: p.file, write: true });
  assert.strictEqual(r4.code, 0, p.text(r4));
  assert.strictEqual(fs.readFileSync(p.file, 'utf8'), candidate);
  assert.ok(candidate.includes('return round(order.total * 0.19, 2)') && candidate.split('\n').length === PY.split('\n').length + state.notices.length);
  assert.ok(!fs.existsSync(work), 'the work folder is removed');
});

test('accepted as written, not matched, changed since the check, and Windows line ends', () => {
  const straight = 'def a():\n    send("B", "Ping")\n\ndef b():\n    send("A", "Pong")\n';
  const p = project(straight.replace(/\n/g, '\r\n'));
  const wf = { workflow: { steps: [{ message: { from: 'A', to: 'B', label: 'Ping', line: 2 } }, { message: { from: 'B', to: 'A', label: 'Pong', line: 5 } }] } };
  const r = commands['code-check']({ _: [], file: p.file, reading: p.put('r.json', wf) });
  assert.strictEqual(r.code, 0);
  assert.match(p.text(r), /ACCEPTED as written/);
  assert.match(p.text(commands['code-rewrite']({ _: [], file: p.file, edits: p.put('e.json', { edits: [{ insert_before: 1, text: 'x' }] }) })), /nothing to rewrite/);
  wf.workflow.steps.pop();
  const nm = commands['code-check']({ _: [], file: p.file, reading: p.put('r.json', wf) });
  assert.strictEqual(nm.code, 1);
  assert.match(p.text(nm), /NOT MATCHED[\s\S]*line +5 +\(not in your reading\)/);
  assert.match(p.text(commands['code-check']({ _: [], file: p.file, reading: p.put('r.json', { workflow: { steps: [] } }) })), /NOT READ/);

  const q = project(PY.replace(/\n/g, '\r\n'));
  commands['code-check']({ _: [], file: q.file, reading: q.put('reading.json', reading(PY)) });
  const dir = path.join(q.dir, '.stjp', 'code'); const work = path.join(dir, fs.readdirSync(dir)[0]);
  const state = JSON.parse(fs.readFileSync(path.join(work, 'state.json'), 'utf8'));
  assert.strictEqual(commands['code-rewrite']({ _: [], file: q.file, edits: q.put('edits.json', editsFor(PY, state.notices)) }).code, 0);
  const candidate = fs.readFileSync(path.join(work, 'candidate.py'), 'utf8');
  const sends = state.notices.map((n) => ({ message: { from: n.by, to: n.to, label: n.label, line: candidate.split('\n').findIndex((l) => l.includes(`"${n.to}", "${n.label}"`)) + 1 } }));
  assert.strictEqual(commands['code-confirm']({ _: [], file: q.file, reading: q.put('rb.json', reading(candidate, sends)) }).code, 0);
  fs.appendFileSync(q.file, '# edited by the user\r\n');
  assert.match(q.text(commands['code-confirm']({ _: [], file: q.file, write: true })), /changed since stjp code-check/);
  fs.writeFileSync(q.file, PY.replace(/\n/g, '\r\n'));
  assert.strictEqual(commands['code-confirm']({ _: [], file: q.file, write: true }).code, 0);
  assert.strictEqual(fs.readFileSync(q.file, 'utf8'), candidate.replace(/\n/g, '\r\n'), 'the file keeps its line ends');
});
