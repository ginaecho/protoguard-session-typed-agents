'use strict';
// The STJP session engine, as functions over a plain session object.
//   scheduler: the roles that may act now (those with an enabled send)
//   gate:      a message is admitted only if the sender's EFSM allows exactly that send now,
//              its payload fits the declared type, and its loop bound (@max) is not used up
// Delivery is asynchronous: a message waits in the receiver's buffer until the receiver's
// EFSM reaches the matching receive (FIFO per sender).
const bounds = require('./bounds');
const facts = require('./facts');
const { headOf } = require('./needs');

function newSession({ id, workflow, analysis, enforcement }) {
  const session = {
    id, workflow: workflow.id, task: workflow.task, protocol: analysis.protocol,
    roles: [...analysis.roles], efsms: analysis.efsms, projections: analysis.projections,
    bounds: { ...(analysis.bounds || {}) },
    // a compiled workflow: branch notices (sent by the program) and what each message carries
    notices: { ...(analysis.notices || {}) }, descriptions: { ...(analysis.descriptions || {}) }, descriptionsBy: { ...(analysis.descriptionsBy || {}) },
    views: { ...(analysis.views || {}) },
    boundGroups: { ...(analysis.boundGroups || {}) }, relays: { ...(analysis.relays || {}) },
    stopMarks: { ...(analysis.stopMarks || {}) },   // the interim result that ends an honest stop path
    restatements: { ...(analysis.restatements || {}) },   // a redo's resent message -> the label it restates
    // typed facts (facts.js): each label's fields, its checks, and the branch conditions
    facts: { ...(analysis.facts || {}) }, checks: { ...(analysis.checks || {}) }, conditions: { ...(analysis.conditions || {}) },
    roleKinds: { ...(analysis.roleKinds || {}) },   // tools and processes the program plays (v0.2)
    carries: { ...(analysis.carries || {}) },       // "From>To>Label" -> the messages the program attaches (needs.js)
    knowledge: analysis.knowledge || null,          // role -> its part of the protocol and its rules (knowledge.js)
    states: {}, buffers: {}, log: [], step: 0, rejected: 0,
    enforcement, started: new Date().toISOString(),
  };
  for (const role of session.roles) {
    session.states[role] = session.efsms[role].initial;
    session.buffers[role] = [];
  }
  return session;
}

const transitionsFrom = (s, role, dir) =>
  s.efsms[role].transitions.filter((t) => t.src === s.states[role] && t.dir === dir);

// the sends the EFSM allows now, minus those whose loop bound (@max) is used up
const allowedSends = (s, role) =>
  transitionsFrom(s, role, 'send').filter((t) => !bounds.exhausted(s, t.label))
    .map((t) => ({ to: t.peer, label: t.label, payload: t.payload }));

const isFinal = (s, role) => s.efsms[role].accepting.includes(s.states[role]);

// move buffered messages into their receivers while any receive is enabled
function deliver(s) {
  let progress = true;
  while (progress) {
    progress = false;
    for (const role of s.roles) {
      const buffer = s.buffers[role];
      const headOf = new Set();
      for (let i = 0; i < buffer.length && !progress; i++) {
        const msg = buffer[i];
        if (headOf.has(msg.from)) continue;          // FIFO per sender
        headOf.add(msg.from);
        const t = transitionsFrom(s, role, 'receive').find((x) => x.peer === msg.from && x.label === msg.label);
        if (!t) continue;
        s.states[role] = t.dst;
        buffer.splice(i, 1);
        s.log.push({ kind: 'deliver', step: msg.step, to: role });
        progress = true;
      }
    }
  }
}

function frontier(s) {
  deliver(s);
  return s.roles.map((role) => ({ role, allowed: allowedSends(s, role) })).filter((f) => f.allowed.length);
}

function status(s) {
  const front = frontier(s);
  const buffered = s.roles.reduce((n, r) => n + s.buffers[r].length, 0);
  const complete = buffered === 0 && s.roles.every((r) => isFinal(s, r));
  return {
    complete,
    stuck: !complete && front.length === 0,
    frontier: front,
    waiting: s.roles.filter((r) => !isFinal(s, r) && !front.some((f) => f.role === r)),
    unfinished: s.roles.filter((r) => !isFinal(s, r)),
  };
}

// a field of a typed message: money and numbers are read as facts.js reads them ("USD 6,800.00")
const typeFits = (type, value) => {
  const n = facts.parseNumber(value);
  if (['int', 'integer', 'long'].includes(type)) return Number.isInteger(n);
  if (['double', 'float', 'real', 'number', 'decimal'].includes(type)) return n !== null;
  if (['bool', 'boolean'].includes(type)) return typeof value === 'boolean' || /^(true|false)$/i.test(String(value ?? '').trim());
  return true;
};

// a single-valued payload is checked against Int / Double / Bool; other types are free text.
// A payload of several fields (a typed message) must be a JSON object that has every field but
// "note", each of its declared type; a field the workflow marks may_be_missing (mayBeMissing:
// its names) may hold "not supplied" instead.
function payloadFits(declared, value, mayBeMissing = []) {
  const fields = String(declared || '').split(',').map((p) => p.split(':').map((x) => x.trim())).filter((p) => p[0]);
  // named fields ("total: Double, note: String"): a typed message, a JSON object; unnamed values
  // ("Int, String") of a hand-written protocol stay free, as before
  if (fields.length > 1 && fields.every((p) => p.length === 2)) {
    let obj = null;
    try { obj = JSON.parse(String(value ?? '')); } catch (e) { obj = null; }
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return false;
    return fields.every(([name, type]) => name === 'note' || (mayBeMissing.includes(name) && facts.isNotSupplied(obj[name])) ||
      (obj[name] !== undefined && obj[name] !== null && obj[name] !== '' && typeFits(String(type || '').toLowerCase(), obj[name])));
  }
  const types = fields.map((p) => String(p[p.length - 1]).toLowerCase());
  if (types.length !== 1) return true;
  const v = String(value ?? '').trim();
  if (['int', 'integer', 'long'].includes(types[0])) return /^[-+]?\d+$/.test(v);
  if (['double', 'float', 'real', 'number', 'decimal'].includes(types[0])) return v !== '' && Number.isFinite(Number(v));
  if (['bool', 'boolean'].includes(types[0])) return /^(true|false)$/i.test(v);
  return true;
}

function gateVerdict(s, from, to, label, payload) {
  if (!s.roles.includes(from)) return `unknown role ${from}; roles: ${s.roles.join(', ')}`;
  if (!s.roles.includes(to)) return `unknown role ${to}; roles: ${s.roles.join(', ')}`;
  const allowed = allowedSends(s, from);
  const match = allowed.find((a) => a.to === to && a.label === label);
  if (!match) {
    if (bounds.exhausted(s, label) && transitionsFrom(s, from, 'send').some((t) => t.label === label && t.peer === to)) {
      return `${label} has reached its bound (@max ${s.bounds[label]}); choose another branch: ` +
        `${allowed.map((a) => a.label).join(', ') || 'none'}`;
    }
    return allowed.length
      ? `${from} may not send ${label} to ${to} now`
      : `${from} has no send enabled now (it must wait for a message, or it has finished)`;
  }
  const mayBeMissing = Object.entries((s.facts || {})[label] || {}).filter(([, f]) => f && f.may_be_missing).map(([n]) => n);
  const declared = ['tool', 'process'].includes(s.roleKinds?.[from]?.kind) ? match.payload
    : facts.payloadOf({ fields: (s.facts || {})[label] }, { escapeKeywords: false }) || match.payload;
  if (!payloadFits(declared, payload, mayBeMissing)) {
    return String(declared || '').includes(',')
      ? `the payload must be a JSON object with the fields ${declared} (note is optional); got ${String(payload).slice(0, 200)}`
      : `payload ${JSON.stringify(payload)} does not fit ${label}(${declared})`;
  }
  return null;
}

// the gate: admit (and apply) or reject one message
function send(s, from, to, label, payload) {
  deliver(s);
  const reason = gateVerdict(s, from, to, label, payload);
  if (reason) {
    s.rejected += 1;
    s.log.push({ kind: 'reject', from, to, label, reason });
    return { admitted: false, reason, allowed: s.roles.includes(from) ? allowedSends(s, from) : [] };
  }
  const t = transitionsFrom(s, from, 'send').find((x) => x.peer === to && x.label === label);
  const attached = attachments(s, from, to, label);
  const sent = attached.length ? withAttached(payload, attached) : payload;
  s.states[from] = t.dst;
  s.step += 1;
  s.buffers[to].push({ step: s.step, from, label, payload: sent });
  s.log.push({ kind: 'send', step: s.step, from, to, label, payload: sent,
    ...(attached.length ? { own: payload, attached } : {}) });
  deliver(s);
  return { admitted: true, step: s.step };
}

// what the program attaches to a message that "carries" others: for each carried label, the newest
// message with that head noun the sender sent, received, or received attached ("Code" carries the
// newest code: a FixedCode after a fix), word for word as it was sent
function attachments(s, from, to, label) {
  const want = (s.carries || {})[`${from}>${to}>${label}`];
  if (!want || !want.length) return [];
  const seen = history(s, from).reverse();
  const out = [];
  for (const c of want) {
    const h = headOf(c);
    let found = null;
    for (const e of seen) {
      if (headOf(e.label) === h && !(s.notices || {})[e.label]) {
        // a message about the document that carries the document itself (TestedCode carrying the Code): the document
        const inner = (e.attached || []).find((x) => headOf(x.label) === h);
        found = inner || { label: e.label, from: e.from, step: e.step, payload: e.own !== undefined ? e.own : e.payload };
        break;
      }
      const a = (e.attached || []).find((x) => headOf(x.label) === h);
      if (a) { found = a; break; }
    }
    if (found && !out.some((o) => o.label === found.label && o.from === found.from)) out.push(found);
  }
  return out;
}
const asText = (p) => (typeof p === 'string' ? p : JSON.stringify(p, null, 1));
// a typed payload (an object, or the JSON text of one, as roles answer) keeps its fields readable: the attachments go
// in as one more key; plain text gets them after it
function withAttached(payload, attached) {
  const key = { attached_by_program: Object.fromEntries(attached.map((a) => [`${a.label} from ${a.from}`, asText(a.payload)])) };
  if (payload && typeof payload === 'object' && !Array.isArray(payload)) return { ...payload, ...key };
  if (typeof payload === 'string' && /^\s*\{/.test(payload)) {
    try {
      const obj = JSON.parse(payload);
      if (obj && typeof obj === 'object' && !Array.isArray(obj)) return JSON.stringify({ ...obj, ...key });
    } catch (e) { /* not JSON: plain text */ }
  }
  return `${asText(payload)}\n\n${attached.map((a) => `[attached by the program, word for word: ${a.label} from ${a.from}]\n` +
    asText(a.payload)).join('\n\n')}`;
}

// what a role has sent and received so far, oldest first
function history(s, role) {
  const received = new Set(s.log.filter((e) => e.kind === 'deliver' && e.to === role).map((e) => e.step));
  return s.log.filter((e) => e.kind === 'send' && (e.from === role || (e.to === role && received.has(e.step))));
}

module.exports = { allowedSends, frontier, history, isFinal, newSession, payloadFits, send, status };
