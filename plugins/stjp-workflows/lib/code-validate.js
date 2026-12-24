'use strict';
// Validating the interaction of a program in any language, for a coding agent (stjp code-check / code-rewrite /
// code-confirm). The agent is the model: it reads the interaction out of the code and writes the edits. Everything
// here is code and decides the result:
//   mapping        every message of the reading is tied to the line that sends it, and every sending line of the
//                  code is in the reading
//   check          the ProtoGuard checker validates the workflow and repairs it with branch notices when needed
//   applyEdits     the agent's line edits are applied; every line it does not name stays as it is
//   rewriteCheck   the rewrite keeps every original sending line, and the only new sends are the notices
//   difference     the workflow read back from the rewrite is the accepted one (payloads, loop names and branch
//                  order aside)
// What still rests on the agent's reading: the order of the messages and which branch they are in. The code is not
// compiled or run.
const checker = require('./checker');
const g = require('./mpst/gtype');
const W = require('./mpst/workflow');

const CALL = /([A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)\s*(?:<[^<>()]*>)?\s*\(/g;
const DEFINES = /(?:\b(?:def|function|func|fn|void|class|new|public|private|protected|internal|static|override|virtual|async|Task|ValueTask)\b(?:\s*<[^<>]*>)?\s+)$/;
const KEYWORDS = new Set(['if', 'for', 'while', 'switch', 'return', 'await', 'catch', 'using', 'print', 'elif', 'with', 'lock', 'foreach']);

const flat = (text) => String(text ?? '').toLowerCase().replace(/[^a-z0-9]/g, '');
const rootOf = (mod) => mod.order.find((n) => !mod.protocols[n].aux);

// the calls a line makes, as "owner.method" (the last two parts); definitions and keywords are not calls
function calls(line) {
  const out = [];
  for (const m of line.matchAll(CALL)) {
    const name = m[1].replace(/\s/g, '').split('.').slice(-2).join('.');
    if (KEYWORDS.has(name.split('.').pop()) || DEFINES.test(line.slice(0, m.index))) continue;
    out.push(name);
  }
  return out;
}

function messageSteps(steps) {
  const out = [];
  for (const s of Array.isArray(steps) ? steps : []) {
    if (!s || typeof s !== 'object') continue;
    if (s.message && typeof s.message === 'object') out.push(s.message);
    for (const b of (s.decision && s.decision.branches) || []) out.push(...messageSteps(b && b.steps));
    out.push(...messageSteps(s.loop && s.loop.steps));
  }
  return out;
}

const lineOf = (m, count) => (Number.isInteger(m.line) && m.line > 0 && m.line <= count ? m.line : 0);

// the calls that send a message in this code: the fewest such that every cited line makes one of them
function sendCalls(code, workflow) {
  const lines = code.split('\n');
  const cited = new Set(messageSteps(workflow.steps).map((m) => lineOf(m, lines.length)).filter(Boolean));
  const perLine = [...cited].map((n) => new Set(calls(lines[n - 1])));
  const chosen = [];
  for (;;) {
    const open = perLine.filter((set) => !chosen.some((c) => set.has(c)));
    if (!open.length) return chosen;
    if (open.some((set) => !set.size)) return [];
    const count = {};
    for (const set of open) for (const c of set) count[c] = (count[c] || 0) + 1;
    chosen.push(Object.keys(count).sort((a, b) => count[b] - count[a] || (a < b ? -1 : 1))[0]);
  }
}

const sendLines = (code, sending) => code.split('\n').map((line, i) => [i + 1, line.trim()])
  .filter(([n, text]) => calls(text).some((c) => sending.includes(c)) && n);

// { ok, calls, rows: [{from, to, label, line, text, ok, problem}], uncovered: [{line, text}] }
function mapping(code, workflow) {
  const lines = code.split('\n');
  const sending = sendCalls(code, workflow);
  const sites = new Map(sendLines(code, sending));
  const used = new Set();
  const rows = messageSteps(workflow.steps).map((m) => {
    const n = lineOf(m, lines.length);
    const text = n ? lines[n - 1].trim() : '';
    const f = flat(text);
    const problem = !text ? 'the reading names no line of the code for it'
      : !sites.has(n) ? 'the line makes no call that sends a message'
        : !f.includes(flat(m.label)) && !f.includes(flat(m.to)) ? 'the line names neither this message nor its receiver' : '';
    used.add(n);
    return { from: m.from, to: m.to, label: m.label, line: n || null, text, ok: !problem, problem };
  });
  const uncovered = [...sites].filter(([n]) => !used.has(n)).map(([line, text]) => ({ line, text }));
  return { ok: rows.length > 0 && rows.every((r) => r.ok) && !uncovered.length, calls: sending, rows, uncovered };
}

// why `rewritten` is not "the original plus the notice sends"; [] when it is
function rewriteCheck(original, rewritten, sending, notices) {
  const before = sendLines(original, sending).map(([, t]) => t);
  const fresh = sendLines(rewritten, sending).map(([, t]) => t);
  const problems = [];
  for (const t of before) {
    const i = fresh.indexOf(t);
    if (i >= 0) fresh.splice(i, 1); else problems.push(`an original send was changed or removed: ${t}`);
  }
  const labels = notices.map((n) => flat(n.label));
  for (const t of fresh) if (!labels.some((l) => flat(t).includes(l))) problems.push(`a send was added that is not a notice: ${t}`);
  for (const n of notices) {
    if (!fresh.some((t) => flat(t).includes(flat(n.label)) && flat(t).includes(flat(n.to)))) problems.push(`the notice ${n.label} to ${n.to} is not sent by a line of its own`);
  }
  return problems;
}

// the code with the edits applied: {"edits": [{"insert_before": N, "text": "..."}, {"replace": [N, M], "text": "..."}]}
function applyEdits(code, edits) {
  if (!Array.isArray(edits) || !edits.length) throw new Error('no edits given');
  const lines = code.split('\n');
  const spans = edits.map((e) => {
    if (!e || typeof e !== 'object' || typeof e.text !== 'string') throw new Error('an edit has no text');
    let first; let last = null;
    if ('insert_before' in e) first = e.insert_before;
    else if (Array.isArray(e.replace) && e.replace.length === 2) [first, last] = e.replace;
    else throw new Error('an edit names neither insert_before nor replace: [first, last]');
    if (!Number.isInteger(first) || (last !== null && !Number.isInteger(last))) throw new Error("an edit's line numbers are not whole numbers");
    if (first < 1 || first > lines.length + 1 || (last !== null && (last < first || last > lines.length))) throw new Error(`an edit names lines outside the code (1 to ${lines.length})`);
    return [first, last === null ? first - 1 : last, e.text.split('\n')];
  }).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  spans.forEach((a, i) => {
    const b = spans[i + 1];
    if (b && ((a[1] >= b[0] && a[1] >= a[0]) || (a[0] === b[0] && a[1] === b[1]))) throw new Error('two edits overlap');
  });
  for (const [first, last, text] of spans.reverse()) lines.splice(first - 1, last - first + 1, ...text);
  return lines.join('\n');
}

// a protocol body without payloads and loop names, branches in a fixed order: equal shapes = same workflow
function shape(body) {
  const loops = new Map();
  const walk = (block, last) => (block || []).flatMap((s, i) => {
    const tail = last && i === block.length - 1;
    if (s.t === 'msg') return [['msg', s.from, s.to, s.label]];
    if (s.t === 'choice') return [['choice', s.at, s.branches.map((b) => walk(b, tail)).sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1))]];
    if (s.t === 'rec') { loops.set(s.name, loops.size); return [['loop', loops.get(s.name), walk(s.body, tail)]]; }
    if (s.t === 'continue') return [['repeat', loops.has(s.name) ? loops.get(s.name) : -1]];
    if (s.t === 'stop') return tail ? [] : [['end']];
    return [[s.t, s.proto]];
  });
  return walk(body, true);
}

const messagesOf = (body) => new Set(g.msgs(body).map((m) => `${m.from} -> ${m.to}: ${m.label}`));

function difference(want, have) {
  if (JSON.stringify(shape(want)) === JSON.stringify(shape(have))) return [];
  const a = messagesOf(want); const b = messagesOf(have);
  const out = [...[...a].filter((m) => !b.has(m)).sort().map((m) => `missing in the code: ${m}`),
    ...[...b].filter((m) => !a.has(m)).sort().map((m) => `not in the accepted workflow: ${m}`)];
  return out.length ? out : ['the same messages, but in a different order or in different branches'];
}

// the workflow of a reading as a global type: { ok, errors, mod, body }
function parse(workflow) {
  if (!workflow || !Array.isArray(workflow.steps)) return { ok: false, errors: ['the reading has no "workflow": {"steps": [...]}'] };
  const clean = JSON.parse(JSON.stringify(workflow));
  messageSteps(clean.steps).forEach((m) => { delete m.line; });
  if (!messageSteps(clean.steps).length) return { ok: false, errors: ['the reading has no message: the code has no interaction between participants'] };
  let r;
  try { r = W.fromSteps(clean); } catch (e) { return { ok: false, errors: [`cannot read the workflow steps: ${e.message}`] }; }
  if (!r.ok) return { ok: false, errors: r.errors };
  return { ok: true, errors: [], mod: r.mod, body: r.mod.protocols[rootOf(r.mod)].body };
}

// the checker's verdict on a reading: { ok, errors, acceptedAsWritten, notices: [{label, by, to, when}] (one per
// notice message to send), body, steps (the accepted workflow, notices included) }
function check(workflow) {
  const p = parse(workflow);
  if (!p.ok) return { ok: false, stage: 'parse', errors: p.errors };
  const limited = new Set();
  (function walk(list) {
    for (const s of list || []) {
      if (s.loop) { if (Number.isInteger(s.loop.max)) limited.add(s.loop.name); walk(s.loop.steps); }
      for (const b of (s.decision && s.decision.branches) || []) walk(b.steps);
    }
  })(workflow.steps);
  const v = checker.checkOrRepair(g.renderModule(p.mod, 'nuscr'));
  if (!v.ok) return { ok: false, stage: 'checker', errors: v.errors };
  const mod = g.parseModule(v.source);
  const body = mod.protocols[rootOf(mod)].body;
  // one entry per notice message: the same notice label is sent to every role that must learn the decision
  const notices = g.msgs(body).filter((m) => v.notices[m.label])
    .map((m) => ({ label: m.label, by: m.from, to: m.to, when: v.notices[m.label].when || v.notices[m.label].branch || '' }));
  const steps = W.toWorkflow(mod, { name: workflow.workflow_name, isNotice: () => false }).steps;
  (function trim(list) {
    for (const s of list) {
      if (s.message) delete s.message.content;
      if (s.loop) { if (!limited.has(s.loop.name)) delete s.loop.max; trim(s.loop.steps); }
      if (s.decision) s.decision.branches.forEach((b) => trim(b.steps));
    }
  })(steps);
  return { ok: true, errors: [], acceptedAsWritten: !v.repaired, notices, body, steps };
}

const numbered = (code) => code.split('\n').map((line, i) => `${String(i + 1).padStart(4)}| ${line}`).join('\n');

// the changed lines of a rewrite, for the user: the line number before, the line number after, "+" added or
// "-" removed, with two lines around each change
function diff(before, after) {
  const a = before.split('\n'); const b = after.split('\n');
  const table = Array.from({ length: a.length + 1 }, () => new Uint32Array(b.length + 1));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) table[i][j] = a[i] === b[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
  const rows = [];
  let i = 0; let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) { rows.push([' ', i + 1, j + 1, a[i]]); i++; j++; }
    else if (j < b.length && (i === a.length || table[i][j + 1] >= table[i + 1][j])) { rows.push(['+', '', j + 1, b[j]]); j++; }
    else { rows.push(['-', i + 1, '', a[i]]); i++; }
  }
  const keep = rows.map((r, k) => rows.slice(Math.max(0, k - 2), k + 3).some((x) => x[0] !== ' '));
  const lines = [];
  rows.forEach((r, k) => {
    if (keep[k]) lines.push(`${String(r[1]).padStart(4)} ${String(r[2]).padStart(4)} ${r[0]} ${r[3]}`);
    else if (keep[k - 1]) lines.push('  ...');
  });
  return { added: rows.filter((r) => r[0] === '+').length, removed: rows.filter((r) => r[0] === '-').length, lines };
}

module.exports = { applyEdits, calls, check, diff, difference, mapping, messageSteps, numbered, parse, rewriteCheck, sendLines, shape };
