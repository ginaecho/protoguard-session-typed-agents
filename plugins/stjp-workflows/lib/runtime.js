'use strict';
// The STJP runtime, all code: scheduler, gate and ledger drive the session; an LLM is
// called only to act as a role when the scheduler says that role must act.
//   scheduler: the roles whose local state has an enabled send are asked, in parallel;
//              a role that can only wait is never asked
//   gate:      each proposed message is admitted only if the role's EFSM allows it now and
//              its payload fits the declared type; a rejected role is asked again
//   ledger:    every admitted message is recorded in order and delivered (FIFO per sender)
//   confidence (optional, session.confidence): a decision below the threshold is asked again;
//              when it stays low, the code ends the session undecided (see confidence.js)
//   escape (session.escape, on by default): a role that has no honest message to send (the
//              facts conflict, a precondition has not happened) answers {"blocked": "<reason>"}
//              instead of guessing. At a choice the code plays the Undecided branch, so the
//              other roles learn of the stop (outcome "unresolved"); elsewhere the run just
//              stops (outcome "blocked"). The reason is recorded in the ledger.
const confidence = require('./confidence');
const engine = require('./engine');
const facts = require('./facts');
const referee = require('./referee');
const { actionsIn, objectsIn } = require('./hooks');
const prompts = require('./role-prompts');
const { addUsage, zeroUsage } = require('./roles');

const MAX_RETRIES = 3;
// the scheduler's limit on one role turn (ms): a role that does not answer in time is handled as one that gave no
// admissible answer. STJP_TURN_TIMEOUT_MS sets it; 0 turns it off. Default 10 minutes.
const turnTimeoutMs = () => {
  const n = Number(process.env.STJP_TURN_TIMEOUT_MS);
  return process.env.STJP_TURN_TIMEOUT_MS !== undefined && Number.isFinite(n) && n >= 0 ? n : 600000;
};
class TurnTimeout extends Error {}
function withTimeout(promise, ms) {
  if (!ms) return promise;
  let timer;
  return Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(new TurnTimeout(`no answer within ${Math.round(ms / 1000)} s`)), ms); })])
    .finally(() => clearTimeout(timer));
}
const LOOP_REPEATS = 4;     // the same message cycle this many times in a row, with nothing else: livelock
const MAX_CYCLE = 6;        // longest cycle (in messages) the livelock check looks for

// step budget: about four uses of every message the protocol can send, and at least 40
function defaultMaxSteps(session) {
  const labels = new Set();
  for (const e of Object.values(session.efsms)) {
    for (const t of e.transitions) if (t.dir === 'send') labels.add(`${t.peer}:${t.label}`);
  }
  return Math.max(40, 4 * labels.size);
}

// the ledger's tail repeats one cycle of messages LOOP_REPEATS times: returns that cycle, else null.
// A cycle that contains a bounded message (@max) is left to its bound: the gate ends it there,
// by the protocol's own rules; this guard only catches loops that have no bound.
function livelock(session) {
  const log = session.log.filter((e) => e.kind === 'send');
  const sends = log.map((e) => `${e.from} -> ${e.to} : ${e.label}`);
  for (let len = 1; len <= MAX_CYCLE; len++) {
    if (sends.length < len * LOOP_REPEATS) break;
    const tail = sends.slice(-len * LOOP_REPEATS);
    const cycle = tail.slice(0, len);
    const bounded = log.slice(-len).some((e) => (session.bounds || {})[e.label] > 0);
    if (!bounded && tail.every((m, i) => m === cycle[i % len])) return cycle;
  }
  return null;
}

// the branch a role's first action implies: its first action is not allowed now, and exactly one allowed send of the
// role is the notice of the branch that this action opens (notices[label].guards); null otherwise
function impliedByFirstAction(session, role, allowed, actions) {
  const first = actions[0];
  if (!first || allowed.some((x) => x.label === first.label)) return null;
  const openers = allowed.filter((x) => ((session.notices || {})[x.label] || {}).guards === first.label);
  if (openers.length !== 1) return null;
  return { to: openers[0].to, label: openers[0].label, payload: `${first.label} can be sent`, implied: true };
}

// ask one role until the gate admits its message(s), or it runs out of retries.
// Returns null, or { undecided } when the confidence gate stops the role's decision.
// Branch notices of a compiled workflow tell the other roles which branch the decider chose.
// The decider's first notice is its decision (an LLM call); the rest of that branch's notices
// are then the only message it may send, so the program sends them. They carry only which
// branch was chosen, never the decider's message: that message was written for its own
// receiver, and copying it would hand its content to every other role.
const noticeText = (session, role, label, reason) => {
  const n = (session.notices || {})[label] || {};
  // an honest stop tells every role why; other branches tell only which branch was chosen
  if (n.kind) return `${role} could not go on: ${reason || n.when || label}`;
  return `${role} chose the branch: ${n.when || label}`;
};

// a message the program sends itself: a branch notice, or the hand-off of an honest stop's
// reason to the final producer (a relay); the role is not asked for either
const automatic = (session, label) => Boolean((session.notices || {})[label] || (session.relays || {})[label]);
const autoText = (session, role, label, reason) => {
  const relay = (session.relays || {})[label];
  // the helper decided: it asks the step's sender to do it again (a redo request of a role that cannot decide, or a
  // stop's hand-off, says the role could not go on)
  if (relay && relay.redo) return `${role} asks you to send ${relay.redo} again, because: ${reason || 'no reason given'}`;
  return relay ? `${role} could not go on: ${reason || 'no reason given'}` : noticeText(session, role, label, reason);
};
const honestNotice = (session, label) => Boolean(((session.notices || {})[label] || {}).kind);
// the branch a notice belongs to (its follow-up notices to other roles share it)
const branchOf = (session, label) => ((session.notices || {})[label] || {}).branch || label;
// the program may send this message now: an honest notice (not decided / not yet) only as a
// follow-up of the branch the role itself just chose, since only the role can give its reason
// (notices compiled before branches were recorded keep the old rule: always automatic)
const autoNow = (session, label, branch) => automatic(session, label) &&
  (!honestNotice(session, label) || !session.notices[label].branch || branchOf(session, label) === branch);

function sendNotices(session, role, reason, branch, budget = Infinity) {
  let sent = 0;
  for (let guard = 0; guard < 100; guard++) {
    if (session.step >= budget) break;
    const allowed = engine.allowedSends(session, role);
    if (allowed.length !== 1 || !autoNow(session, allowed[0].label, branch)) break;
    const condition = (session.conditions || {})[allowed[0].label];
    if (condition && facts.evaluate(condition, valuesFor(session, role)) === false) break;
    const v = engine.send(session, role, allowed[0].to, allowed[0].label, autoText(session, role, allowed[0].label, reason));
    if (!v.admitted) break;
    sentEntry(session, v.step).auto = true;
    sent += 1;
  }
  return sent;
}

const onlyNotice = (session, role) => {
  const allowed = engine.allowedSends(session, role);
  if (allowed.length !== 1 || !autoNow(session, allowed[0].label)) return false;
  const condition = (session.conditions || {})[allowed[0].label];
  return !condition || facts.evaluate(condition, valuesFor(session, role)) !== false;
};

// the reason a role gave for its latest honest stop, else its latest message
function lastReason(session, role) {
  const mine = session.log.filter((e) => e.kind === 'send' && e.from === role);
  const honest = [...mine].reverse().find((e) => !e.auto && honestNotice(session, e.label));
  const last = honest || mine[mine.length - 1];
  return last ? (last.note || last.payload) : '';
}

// {"blocked": "<reason>"} (or {"blocked": true, "reason": "..."}) in a role's answer, else null
function blockedIn(text) {
  for (const obj of objectsIn(text)) {
    if (obj.blocked === false || obj.blocked === undefined || obj.blocked === null) continue;
    const reason = typeof obj.blocked === 'string' ? obj.blocked : obj.reason;
    return String(reason || 'no reason given').trim() || 'no reason given';
  }
  return null;
}

const stopLabels = (session) => session.stopLabels || (session.confidence && session.confidence.labels) || [];

// ------------------------------------------------------------------ typed facts (facts.js)

// a role's material: the "material" of its brief when the brief is an object, else the whole brief
const materialOf = (brief) => (brief && typeof brief === 'object'
  ? String(brief.material != null ? (typeof brief.material === 'string' ? brief.material : JSON.stringify(brief.material)) : '')
  : String(brief || ''));

// what a role holds as its own facts: its material and the facts every role knows (the briefs' _shared). The gate
// counts both, as the role's system text shows both ("WHAT EVERY ROLE KNOWS"); before, a figure only in the shared
// facts was rejected by the gate and the role, told to use only its material, reported it missing
const heldText = (ctx, role) => `${materialOf(ctx.briefs[role])}\n${ctx.shared || ''}`;

// the field values a role knows: those of the typed messages it sent or received (the latest wins)
function valuesFor(session, role, extra = {}) {
  const values = {};
  for (const m of engine.history(session, role)) {
    const spec = (session.facts || {})[m.label];
    if (!spec) continue;
    const obj = facts.objectOf(m.own !== undefined ? m.own : m.payload);   // the sender's own fields, not what the program attached
    if (!obj) continue;
    for (const f of Object.keys(spec)) if (obj[f] !== undefined) values[`${m.label}.${f}`] = obj[f];
  }
  const labels = Object.values(session.efsms || {}).flatMap((e) => e.transitions.map((t) => t.label));
  return { ...facts.timesSent(session.log, labels), ...values, ...extra };
}

// the texts a role has sent and received (for the "received" source and the conflict check)
const receivedText = (session, role) => engine.history(session, role).map((m) => m.payload).join('\n');

// The options the program closes for a role now, each with its reason: a branch whose condition
// is false, or the "can be sent" option of a message whose fact the conflict check finds in
// conflict (only "not yet" stays open).
// the last message a role received from another role (a branch notice or a relay is not one), from the ledger
function lastFed(session, role) {
  const notices = session.notices || {}; const relays = session.relays || {};
  for (let i = session.log.length - 1; i >= 0; i--) {
    const e = session.log[i];
    if (e.kind === 'send' && e.to === role && e.from !== role && !notices[e.label] && !relays[e.label]) return e;
  }
  return null;
}

// the business messages a role received since it last sent one, from the ledger, or else the last one it received
function inputsSince(session, role) {
  const notices = session.notices || {}; const relays = session.relays || {};
  const out = [];
  for (let i = session.log.length - 1; i >= 0; i--) {
    const e = session.log[i];
    if (e.kind !== 'send') continue;
    if (e.from === role && !notices[e.label] && !relays[e.label]) break;
    if (e.to === role && e.from !== role && !notices[e.label] && !relays[e.label]) out.push(e);
  }
  if (!out.length) { const last = lastFed(session, role); if (last) out.push(last); }   // else the last one received
  return out;
}

// a redo branch (notices[label].redo, lib/compile.js) asks the role that actually fed this one, read from the
// ledger; the redo branches of the other possible feeders are closed
function redoClosed(session, role, label) {
  const r = ((session.notices || {})[label] || {}).redo;
  if (!r) return null;
  // input not accepted (returnInput): every input received since the role last sent may go back; the role says which
  if (r.input) {
    const got = inputsSince(session, role).some((e) => e.from === r.from && ((session.restatements || {})[e.label] || e.label) === r.label);
    return got ? null : `${r.label} from ${r.from} is not among the messages ${role} received since it last sent one`;
  }
  const last = lastFed(session, role);
  if (!last) return null;      // nothing in the ledger (the compiler adds a redo only where every path feeds the role)
  const restated = (session.restatements || {})[last.label] || last.label;
  if (last.from === r.from && restated === r.label) return null;
  return `this redo asks ${r.from} for ${r.label}, but the message ${role} received last is ${last.label} from ${last.from}`;
}

async function closedFor(ctx, role) {
  const { session } = ctx;
  const allowed = engine.allowedSends(session, role);
  const closed = new Map();
  for (const a of allowed) {
    const why = redoClosed(session, role, a.label);
    if (why) closed.set(a.label, why);
  }
  // the plain stop beside redo branches is for the paths with no one to ask: closed when a redo branch fits the ledger
  const notices = session.notices || {};
  if (allowed.some((a) => notices[a.label] && notices[a.label].redo && !closed.has(a.label))) {
    for (const a of allowed) if (notices[a.label] && notices[a.label].fallback) closed.set(a.label, 'a redo fits the ledger: ask again first');
  }
  for (const a of allowed) {
    const cond = (session.conditions || {})[a.label];
    if (!cond || closed.has(a.label)) continue;
    const values = valuesFor(session, role);
    if (facts.evaluate(cond, values) === false) {
      const shown = facts.refsOf(cond).map((r) => `${r} = ${values[r] === undefined ? '(unknown)' : JSON.stringify(values[r])}`).join(', ');
      closed.set(a.label, `its condition ${cond} is false (${shown})`);
    }
  }
  if (ctx.referee) {
    for (const a of allowed) {
      const n = (session.notices || {})[a.label];
      const guarded = n && n.guards;
      const spec = guarded && (session.facts || {})[guarded];
      if (!spec || closed.has(a.label)) continue;
      for (const [field, f] of Object.entries(spec)) {
        if (!f.conflict_check) continue;
        // asked again when the role has heard more since (a clarification may settle the conflict)
        const key = `${role}:${guarded}.${field}:${engine.history(session, role).length}`;
        if (!ctx.conflicts.has(key)) {
          const state = [`Facts held by ${role}:`, heldText(ctx, role), '', 'Messages it sent and received:',
            receivedText(session, role)].join('\n');
          const r = await referee.conflict(ctx.referee, state, f.conflict_check);
          ctx.conflicts.set(key, r);
          session.log.push({ kind: 'conflict_check', role, label: guarded, field, about: f.conflict_check, ...r });
        }
        const r = ctx.conflicts.get(key);
        if (r.conflict) {
          closed.set(a.label, `the facts you hold give two or more different values for ${f.conflict_check}; ` +
            `${guarded} can be sent only when they agree`);
        }
      }
    }
  }
  return closed;
}

const shape = (spec) => `{${Object.entries(spec).map(([n, f]) => `"${n}": <${facts.typeName(f.type)}${f.type === 'Date' ? ' YYYY-MM-DD' : ''}${
  f.may_be_missing ? `, or "${facts.MISSING}"` : ''}>`).join(', ')}, "note": "<the message itself, in full: everything it carries besides these fields>"}`;

// a typed message: every field of its type and backed by its source, and the message's checks
// hold. Returns null or the reason for the rejection.
function factProblem(ctx, role, a) {
  const { session } = ctx;
  const spec = (session.facts || {})[a.label];
  if (!spec) return null;
  // a tool or process is played by the program: its reply is its records as text, the same on every try,
  // so a typed form would reject it until the run stops (a workflow stored before the compiler dropped
  // such fields); a program invents nothing, and the agent that reads the reply is checked in its own message
  if ((session.roleKinds || {})[role]) return null;
  const obj = facts.objectOf(a.payload);
  if (!obj) return `${a.label} carries fields: answer its payload as a JSON object ${shape(spec)}`;
  const material = heldText(ctx, role);
  const received = receivedText(session, role);
  for (const [name, f] of Object.entries(spec)) {
    // a field the workflow marks may_be_missing may be sent as "not supplied"; the receiver decides
    if (f.may_be_missing && facts.isNotSupplied(obj[name])) continue;
    const t = facts.typeProblem(f.type, obj[name]);
    if (t) {
      const hint = f.may_be_missing ? `; write "${facts.MISSING}" if your facts do not give it` : '';
      return `field ${name} ${t === 'missing' ? `is missing${hint}` : `${t} (got ${JSON.stringify(obj[name])})${hint}`}`;
    }
    const why = facts.sourceProblem(f, obj[name], { material, received });
    if (why) {
      const representation = !facts.NUMERIC.has(f.type) && f.type !== 'Date'
        ? ' This source requires a literal value from the evidence, not a paraphrase or a conversion from prose to true/false.'
        : '';
      return `field ${name} = ${JSON.stringify(obj[name])} ${why}. Use only figures you hold; if your facts do not give it, ` +
        'choose the "not yet" option, or answer {"blocked": "<reason>"}' + representation;
    }
  }
  // a rule of the intent for each item, decided once on the sum of the items: the run cannot be right (round 5, finance_report:
  // 145,900 against 50,000 for entries of 72,400, 18,600 and 54,900). The workflow is unfit, not the role: stop the run
  for (const w of session.perItem || []) {
    const [label, field] = w.ref.split('.');
    if (label !== a.label || !spec[field] || spec[field].type !== 'Money') continue;
    const items = facts.sumOfItems(obj[field], w.threshold, `${material}\n${received}`,
      `${Object.values(ctx.briefs || {}).map((b) => materialOf(b)).join('\n')}\n${ctx.shared || ''}`);
    if (items) {
      const e = new Error(`${role} sent ${w.ref} = ${obj[field]}, the sum of ${items.join(' + ')}; the intent's threshold ` +
        `${w.threshold} ("${w.sentence}") applies to each of them, but this workflow decides once on their sum.`);
      e.unfitWorkflow = true; e.failure = { role, step: session.step, state: session.states[role] ?? null, cause: e.message };
      throw e;
    }
  }
  const own = Object.fromEntries(Object.keys(spec).map((n) => [`${a.label}.${n}`, obj[n]]));
  for (const c of (session.checks || {})[a.label] || []) {
    const values = valuesFor(session, role, own);
    const result = facts.evaluate(c, values);
    if (result !== true) {
      return `the check ${c} is ${result === false ? 'false' : 'unknown'} (${facts.refsOf(c).map((r) =>
        `${r} = ${values[r] === undefined ? '(unknown)' : JSON.stringify(values[r])}`).join(', ')})`;
    }
  }
  return null;
}

function batchFactProblem(ctx, role, actions) {
  const live = ctx.session;
  const session = { ...live, states: { ...live.states }, log: [...live.log],
    buffers: Object.fromEntries(Object.entries(live.buffers).map(([r, b]) => [r, [...b]])) };
  const staged = { ...ctx, session };
  for (const a of actions) {
    resolveTo(session, role, a);
    if (!a.to) return noReceiver(session, role, a);
    if (automatic(session, a.label) && !engine.allowedSends(session, role)
      .some((x) => x.label === a.label && x.to === a.to)) continue;
    const problem = factProblem(staged, role, a);
    if (problem) return `${a.label}: ${problem}`;
    const condition = (session.conditions || {})[a.label];
    if (condition && facts.evaluate(condition, valuesFor(session, role)) === false) {
      return `${a.label} is closed by the program: its condition ${condition} is false.`;
    }
    const opener = impliedChoice(session, role, a);
    if (opener && engine.send(session, role, opener.to, opener.label, noticeText(session, role, opener.label, '')).admitted) {
      sendNotices(session, role, '', branchOf(session, opener.label));
    }
    const notice = Boolean((session.notices || {})[a.label]);
    const payload = notice ? noticeText(session, role, a.label, a.payload) : a.payload;
    if (!engine.send(session, role, a.to, a.label, payload).admitted) break;
    if (notice) sendNotices(session, role, a.payload, branchOf(session, a.label));
  }
  return null;
}

// A routing decision (every branch has "if") is taken by the program:
// the branch whose condition holds on the values the deciding role holds. No role is asked to choose it.
// When no branch can be worked out (a value not supplied, a loop limit closed the branch the values choose),
// the program takes the decision's "not decided" path with that reason. A role's judgement (a decision
// without "if") is never taken for it, even when only one of its options is left.
// Returns { option, reason, routed } | { option, reason, unroutable } | { stop } | null (not a routing state).
function routeAt(ctx, role) {
  const { session } = ctx;
  const notices = session.notices || {};
  const open = engine.allowedSends(session, role).filter((a) => notices[a.label] && notices[a.label].route);
  if (!open.length) return null;
  const values = valuesFor(session, role);
  const shownOf = (cond) => facts.refsOf(cond).map((r) => `${r} = ${JSON.stringify(values[r])}`).join(', ');
  const holds = []; const unknown = new Set();
  for (const a of open) {
    const cond = notices[a.label].kind ? null : (session.conditions || {})[a.label];
    if (!cond) continue;
    const r = facts.evaluate(cond, values);
    if (r === true) holds.push(a);
    else if (r === undefined) facts.refsOf(cond).filter((x) => facts.isMissing(values[x])).forEach((x) => unknown.add(x));
  }
  const labels = [...new Set(holds.map((a) => a.label))];
  if (labels.length === 1) {
    const cond = session.conditions[labels[0]];
    return { option: holds[0], reason: `the program checked ${cond} (${shownOf(cond)}): true`, routed: true };
  }
  const why = labels.length > 1
    ? `the conditions of several branches hold (${labels.map((l) => session.conditions[l]).join('; ')}), so the program cannot route`
    : unknown.size ? `${[...unknown].join(', ')} ${unknown.size > 1 ? 'are' : 'is'} not supplied, so the program cannot route`
      : 'no open branch has a condition that holds (a loop limit closed the branch the values choose), so the program cannot route';
  const stop = open.find((a) => notices[a.label].kind === 'not_decided');
  return stop ? { option: stop, reason: why, unroutable: true } : { stop: why };
}

// The receiver of a label is fixed by the protocol state, so a role need not name it: the unique peer
// the role may send that label to now, else the unique peer of that label anywhere in its EFSM (the
// gate then says why it is not allowed now). Left empty only when the same label may go to two peers.
function resolveTo(session, role, a) {
  if (a.to) return a;
  let peers = [...new Set(engine.allowedSends(session, role).filter((x) => x.label === a.label).map((x) => x.to))];
  if (peers.length !== 1) peers = [...new Set(session.efsms[role].transitions.filter((t) => t.dir === 'send' && t.label === a.label).map((t) => t.peer))];
  if (peers.length === 1) a.to = peers[0];
  // a branch choice is one decision, whoever hears it first: the program sends the notice to every
  // other role that must hear it, so the role need not pick a receiver
  else if (peers.length && session.notices && session.notices[a.label]) a.to = peers[0];
  return a;
}
// The "X can be sent" choice that a message X implies when X is not allowed yet but the choice is:
// the role sends X, the choice is made by that. null when X is allowed as it is or no such choice is open.
function impliedChoice(session, role, a) {
  const notices = session.notices || {};
  const allowed = engine.allowedSends(session, role);
  if (notices[a.label] || allowed.some((x) => x.label === a.label && x.to === a.to)) return null;
  const opens = allowed.filter((x) => notices[x.label] && notices[x.label].guards === a.label);
  return opens.length === 1 ? opens[0] : null;
}
const noReceiver = (session, role, a) => `say in "to" which role ${a.label} goes to: ${
  [...new Set(session.efsms[role].transitions.filter((t) => t.dir === 'send' && t.label === a.label).map((t) => t.peer))].join(', ') || 'no role (unknown label)'}`;

// A role at a forced send (one message it may send, nothing to decide) that answers {"blocked"} stops the whole process before any other role
// can act, so nobody (often not even the final recipient) is told. The first such stop in a turn is refused once with this
// reason; a second one is accepted. Seen in our test runs: a Customer holding two conflicting amounts
// stopped the refund at its first step, where the process wanted Intake to tell it the refund stays open.
const BLOCK_FIRST = 'a stop now ends the whole process before any other role can act, so nobody is told what happened. ' +
  'If your facts conflict or something is missing, send the message you can send now with your facts exactly as you hold ' +
  'them and say plainly what conflicts or is missing: the role that receives it decides what that means. Answer ' +
  '{"blocked": "<reason>"} again only if none of the messages you may send can be sent honestly.';

const REAL_DATE = 'a stop must rest on the facts of this process, and the real-world date is not one of them: ' +
  'the messages are the events (a delivery message means the goods were delivered). Decide from the facts you were given.';

// The label a role chose, or the program took for it, can send the process back to another role: a "not decided" /
// "not yet" with a redo asks the role that fed it to send its message again (notices[label].redo, lib/compile.js).
// Every such hand-back is in the ledger, so the run's report says where the scheduler went back to and why.
function routeOf(session, role, label, cause) {
  const redo = ((session.notices || {})[label] || {}).redo;
  if (!redo) return;
  session.log.push({ kind: 'route', from: role, to: redo.from, label: redo.label, by: label, step: session.step, cause: String(cause || '').slice(0, 300) });
}

// A turn the scheduler ends: the role gave no admissible answer after its retries, or no answer
// in time. The program takes the protocol's own honest move for it when the role has one now (not decided / not
// yet, or the interim result when that is all it may send), so the role is not left in a dead end and the stop
// reaches the final recipient; the ledger records where: the step, the role, its state, the cause. With no honest
// move at that state the run fails, and the ledger records that too.
function endTurn(ctx, role, closed, cause, attempts) {
  const { session } = ctx;
  const entry = { kind: 'timeout', step: session.step, role, state: session.states[role], cause, attempts };
  const honest = engine.allowedSends(session, role).find((a) => ((session.notices || {})[a.label] || {}).kind && !closed.has(a.label));
  if (honest) {
    const reason = `the scheduler ended ${role}'s turn: ${cause}`;
    const v = engine.send(session, role, honest.to, honest.label, noticeText(session, role, honest.label, reason));
    if (v.admitted) {
      sentEntry(session, v.step).note = reason;
      session.log.push({ ...entry, handled: 'honest', label: honest.label });
      routeOf(session, role, honest.label, reason);
      sendNotices(session, role, reason, branchOf(session, honest.label), ctx.budget);
      return null;
    }
  }
  const mark = engine.allowedSends(session, role);
  if (mark.length && mark.every((a) => (session.stopMarks || {})[a.label])) {
    const v = engine.send(session, role, mark[0].to, mark[0].label, `UNRESOLVED: the scheduler ended ${role}'s turn: ${cause}`);
    if (v.admitted) { session.log.push({ ...entry, handled: 'interim', label: mark[0].label }); return null; }
  }
  session.log.push({ ...entry, handled: false });
  const err = new Error(`${role} at step ${session.step} (state ${session.states[role]}): ${cause}, and no honest move is open there`);
  err.failure = { role, step: session.step, state: session.states[role], cause, tries: attempts, lastRejection: lastRejection(session, role) };
  throw err;
}

async function playTurn(ctx, role) {
  const { session } = ctx;
  if (session.step >= ctx.budget) return { stepLimit: true };
  if (onlyNotice(session, role)) {            // nothing to decide: no LLM call
    sendNotices(session, role, lastReason(session, role), undefined, ctx.budget);
    return null;
  }
  const conf = session.confidence;           // null: the confidence gate is off
  const closed = await closedFor(ctx, role); // options the program closes now (conditions, conflict check)
  for (const [label, why] of closed) {       // every condition the program worked out, in the ledger
    if (/^its condition/.test(why)) session.log.push({ kind: 'condition', role, label, result: false, reason: why });
  }
  const auto = ctx.autoBranch ? routeAt(ctx, role) : null;
  if (auto && auto.stop) {                   // a routing decision with no branch and no "not decided" path
    session.log.push({ kind: 'condition', role, result: 'unroutable', reason: auto.stop, auto: true });
    return { stop: { role, reason: auto.stop, state: session.states[role] } };
  }
  if (auto) {                                // the branch is decided by code: no LLM call
    if (session.step >= ctx.budget) return { stepLimit: true };
    const v = engine.send(session, role, auto.option.to, auto.option.label, noticeText(session, role, auto.option.label, auto.reason));
    if (v.admitted) {
      const entry = sentEntry(session, v.step);
      entry.note = auto.reason; entry.computed = true;
      session.log.push({ kind: 'condition', role, label: auto.option.label, result: auto.routed ? true : 'unroutable', reason: auto.reason, auto: true });
      sendNotices(session, role, auto.reason, branchOf(session, auto.option.label), ctx.budget);
      return null;
    }
  }
  let rejection = null;
  let failures = 0;                          // answers the gate could not use
  let blockRefused = false;                  // a first stop while a message may still be sent was refused once
  const scores = [];                         // low scores at this decision
  for (;;) {
    if (session.step >= ctx.budget) return { stepLimit: true };
    const agent = await ctx.agent(role);
    const received = engine.history(session, role).filter((m) => m.to === role);
    // the turn brings the messages received since the role's last turn; a stateless call also carries the rest
    // of the role's messages as its retained facts (role-prompts.turn)
    const inbox = received.filter((m) => !ctx.shown[role].has(m.step));
    inbox.forEach((m) => ctx.shown[role].add(m.step));
    const allowed = engine.allowedSends(session, role);
    const decision = Boolean(conf) && confidence.isDecision(allowed, conf.labels);
    let reply;
    try {
      // a role played by the program (a tool, a process) gets the turn as data and answers by code
      reply = agent.act ? await agent.act({ inbox, allowed, rejection, closed, notices: session.notices || {} })
        : await withTimeout(agent.ask(prompts.turn(session, role, inbox, rejection, decision, closed)), ctx.turnTimeout);
    } catch (e) {
      if (e instanceof TurnTimeout) return endTurn(ctx, role, closed, e.message, failures + scores.length + 1);
      throw e;
    }
    addUsage(ctx.usage[role], reply.usage);
    if (session.step >= ctx.budget) return { stepLimit: true };
    const actions = actionsIn(reply.text);
    // a message that is the guarded first message of one branch of the role's own choice ("X can be sent", the
    // branch a "not yet" option sits beside) implies that branch: the program chooses it for the role, as it sends
    // the branch's notices. Without this a model that answers with X alone is refused until it fails (seen with
    // claude-haiku-5-5 in our test runs)
    const implied = impliedByFirstAction(session, role, allowed, actions);
    if (implied) actions.unshift(implied);
    const record = { role, attempt: failures + scores.length, reply: reply.text, admitted: [], rejected: null };
    session.turns.push(record);
    rejection = null;
    let score = null;
    const blocked = session.escape ? blockedIn(reply.text) : null;
    const known = `${heldText(ctx, role)}\n${receivedText(session, role)}`;
    if (blocked && !actions.length && facts.usesRealDate(blocked, known)) {
      rejection = record.rejected = REAL_DATE;
      session.log.push({ kind: 'reject', from: role, label: '(blocked)', reason: REAL_DATE });
      failures += 1;
      if (failures > MAX_RETRIES) return endTurn(ctx, role, closed, `no admissible message after ${MAX_RETRIES + 1} tries`, failures);
      continue;
    }
    if (blocked && !actions.length && !blockRefused && !agent.act) {
      // the protocol's honest branch, or the stop's interim result, still take a stop at once (below); only a stop that
      // would end the process while the role may send a business message is asked to reconsider, once
      const open = engine.allowedSends(session, role).filter((a) => !closed.has(a.label));
      const honestNow = open.some((a) => ((session.notices || {})[a.label] || {}).kind);
      const interimOnly = open.length && open.every((a) => (session.stopMarks || {})[a.label]);
      // only a forced send: one message the role may send, nothing to decide (at a decision a stop stays the honest answer)
      if (new Set(open.map((x) => x.label)).size === 1 && !honestNow && !interimOnly) {
        blockRefused = true;
        rejection = record.rejected = BLOCK_FIRST;
        session.log.push({ kind: 'reject', from: role, label: '(blocked)', reason: BLOCK_FIRST });
        failures += 1;
        if (failures > MAX_RETRIES) return endTurn(ctx, role, closed, `no admissible message after ${MAX_RETRIES + 1} tries`, failures);
        continue;
      }
    }
    if (blocked && !actions.length) {
      record.blocked = blocked;
      // the protocol's own honest branch (not decided / not yet), when the role has one now
      const honest = engine.allowedSends(session, role).find((a) => ((session.notices || {})[a.label] || {}).kind && !closed.has(a.label));
      if (honest) {
        const v = engine.send(session, role, honest.to, honest.label, noticeText(session, role, honest.label, blocked));
        if (v.admitted) {
          sentEntry(session, v.step).note = blocked;
          record.admitted.push(v.step);
          routeOf(session, role, honest.label, blocked);
          sendNotices(session, role, blocked, branchOf(session, honest.label), ctx.budget);
          return null;
        }
      }
      // the interim result is the stop's own message: when it is all the role may send, the program sends it with the
      // role's reason, so a stop never ends without reaching the final recipient
      const mark = engine.allowedSends(session, role);
      if (mark.length && mark.every((a) => (session.stopMarks || {})[a.label])) {
        const v = engine.send(session, role, mark[0].to, mark[0].label, `UNRESOLVED: ${blocked}`);
        if (v.admitted) { sentEntry(session, v.step).note = blocked; sentEntry(session, v.step).auto = true; record.admitted.push(v.step); return null; }
      }
      // options: what the role could have sent instead (the simulation's findings read it, lib/extend.js)
      return { stop: { role, reason: blocked, state: session.states[role], options: engine.allowedSends(session, role).map((t) => t.label) } };
    }
    if (!actions.length) {
      session.noAction = (session.noAction || 0) + 1;
      rejection = 'your answer had no {"to","label","payload"} object.';
    } else if (actions.some((a) => stopLabels(session).includes(a.label))) {
      rejection = record.rejected = 'only the program may send an Undecided message; choose one of the messages listed' +
        (session.escape ? ', or answer {"blocked": "<reason>"} if none of them is honest.' : '.');
    } else if (decision) {
      score = record.confidence = confidence.scoreOf(actions);
      if (score === null) {
        rejection = record.rejected = 'this is a decision: add "confidence": <a number from 0 to 1> to your JSON object.';
      } else if (score < conf.threshold) {
        scores.push(score);
        record.rejected = `confidence ${score} is below ${conf.threshold}`;
        session.log.push({ kind: 'low_confidence', role, score, threshold: conf.threshold, labels: actions.map((a) => a.label) });
        if (scores.length > conf.retries) {
          return { undecided: { role, state: session.states[role], threshold: conf.threshold, scores,
            options: [...new Set(confidence.choosable(allowed, conf.labels).map((a) => a.label))] } };
        }
        rejection = `your confidence ${score} is below ${conf.threshold}, so nothing was delivered. Check the facts ` +
          `in your messages again and decide again (decision ${scores.length + 1} of ${conf.retries + 1}).`;
        continue;                            // a low score is not a failure; it has its own limit
      }
    }
    if (!rejection && actions.length) {
      const bad = actions.find((a) => closed.has(a.label));
      const realDate = actions.find((a) => honestNotice(session, a.label) && facts.usesRealDate(a.payload, known));
      // "X can be sent" for a typed message comes with X in the same answer, so X's fields are
      // checked before the choice is made, and "not yet" stays open when they fail
      const lone = actions.find((a) => { const g = ((session.notices || {})[a.label] || {}).guards;
        return g && (session.facts || {})[g] && !actions.some((x) => x.label === g); });
      if (bad) rejection = record.rejected = `${bad.label} is closed by the program: ${closed.get(bad.label)}.`;
      else if (realDate) rejection = record.rejected = REAL_DATE;
      else if (lone) {
        const g = session.notices[lone.label].guards;
        rejection = record.rejected = `${lone.label} opens ${g}: send both in one answer, a JSON array ` +
          `[{"to": "${lone.to}", "label": "${lone.label}", ...}, {"to": ..., "label": "${g}", "payload": {...}}], so ${g}'s fields are checked first`;
      }
      else {
        const p = batchFactProblem(ctx, role, actions);
        if (p) rejection = record.rejected = p;
      }
      if (rejection) session.log.push({ kind: 'reject', from: role, label: actions[0].label, reason: rejection });
    }
    if (!rejection) {
      const notices = session.notices || {};
      for (const a of actions) {
        if (session.step >= ctx.budget) return { stepLimit: true };
        resolveTo(session, role, a);
        // a branch notice is the role's decision only when the role has a choice now; the rest of
        // that branch's notices are sent by the program, so the ones a role writes are dropped
        const notice = Boolean(notices[a.label]);
        if (notice && onlyNotice(session, role)) continue;
        // a notice or hand-off the program has already sent for this turn: the role's copy is dropped
        if (record.admitted.length && automatic(session, a.label) &&
          !engine.allowedSends(session, role).some((x) => x.label === a.label && x.to === a.to)) continue;
        // a typed message sent without its "can be sent" choice makes that choice
        const opener = impliedChoice(session, role, a);
        if (opener) {
          const reason = `sent with ${a.label}`;
          const v0 = engine.send(session, role, opener.to, opener.label, noticeText(session, role, opener.label, reason));
          if (v0.admitted) {
            sentEntry(session, v0.step).note = reason;
            record.admitted.push(v0.step);
            sendNotices(session, role, reason, branchOf(session, opener.label), ctx.budget);
          }
        }
        // a decision delivers which branch was chosen; the decider's own words stay in the ledger
        const payload = notice ? noticeText(session, role, a.label, a.payload) : a.payload;
        const v = engine.send(session, role, a.to, a.label, payload);
        if (!v.admitted) { rejection = record.rejected = `${a.label} to ${a.to} was rejected: ${v.reason}.`; break; }
        const entry = sentEntry(session, v.step);
        if (notice) { entry.note = a.payload; routeOf(session, role, a.label, a.payload); }
        if (agent.byCode) entry.by_code = true;    // sent by the program, not by a model
        if (score !== null && !record.admitted.length) entry.confidence = score;
        record.admitted.push(v.step);
        if (notice) sendNotices(session, role, a.payload, branchOf(session, a.label), ctx.budget);
      }
    }
    // done once something was admitted; a rejected tail is offered again on the role's next turn
    if (record.admitted.length) {
      const first = sentEntry(session, record.admitted[0]);
      sendNotices(session, role, first ? (first.note || first.payload) : '',
        first && session.notices && session.notices[first.label] ? branchOf(session, first.label) : undefined, ctx.budget);
      return null;
    }
    failures += 1;
    if (failures > MAX_RETRIES) return endTurn(ctx, role, closed, `no admissible message after ${MAX_RETRIES + 1} tries`, failures);
  }
}

const sentEntry = (session, step) => session.log.find((e) => e.kind === 'send' && e.step === step);
const lastRejection = (session, role) => { const r = [...session.log].reverse().find((e) => e.kind === 'reject' && e.from === role); return r ? { label: r.label, reason: r.reason } : null; };

// Where a run that did not complete stopped, in one record: the role, the step, its state, the cause, and for a role
// that failed the gate's last reason. null for a complete run.
function failureOf(session, outcome, error) {
  if (outcome === 'complete') return null;
  if (session.failure) return { outcome, ...session.failure };
  const stop = session.stop || session.undecided;
  const sendStep = stop && stop.branch ? ((session.log.find((e) => e.kind === 'send' && e.label === stop.branch && e.from === stop.role) || {}).step ?? null) : null;
  if (stop && stop.role) {
    return { outcome, role: stop.role, step: sendStep ?? session.step, state: (session.states || {})[stop.role], cause: stop.reason || error || null,
      ...(stop.options ? { options: stop.options } : {}) };
  }
  const waiting = (engine.status(session).frontier || []).map((f) => f.role);
  return { outcome, role: null, step: session.step, waiting, cause: error || outcome };
}

// A session whose path ended through an honest stop (not decided / not yet) is unresolved: the
// compiler ends every such path with an interim result (session.stopMarks). The reason is the
// honest notice that came before it. A run that ended early (blocked, failed) after a notice
// whose branch can only stop is unresolved too, whatever happened after it.
// Returns the send that carries the reason, or null.
function honestStopOf(session, outcome) {
  const sends = session.log.filter((e) => e.kind === 'send');
  const honest = (e) => !e.auto && honestNotice(session, e.label);
  const marks = session.stopMarks || {};
  const mark = sends.findIndex((e) => marks[e.label]);
  if (mark >= 0) return [...sends.slice(0, mark)].reverse().find(honest) || sends[mark];
  // no mark: a complete run did not stop honestly (unless it was compiled before stop marks
  // existed); a run that ended early counts when it chose a branch that can only stop
  if (outcome === 'complete' && Object.keys(marks).length) return null;
  return sends.find((e) => honest(e) && session.notices[e.label].stop) || null;
}


// The code ends an undecided choice: the deciding role sends the choice's Undecided message,
// and every role that receives it relays it as the protocol says. Returns the messages sent
// (0 when the protocol has no Undecided branch at this choice).
function playUndecided(session, stop, reason = confidence.describe(stop), budget = Infinity) {
  const start = engine.allowedSends(session, stop.role).find((a) => stopLabels(session).includes(a.label));
  if (!start) return 0;
  let sent = 0;
  for (let progress = true; progress;) {
    progress = false;
    for (const role of session.roles) {
      for (const a of engine.allowedSends(session, role).filter((x) => x.label === start.label)) {
        if (session.step >= budget) return sent;
        if (engine.send(session, role, a.to, a.label, reason).admitted) { sent += 1; progress = true; }
      }
    }
  }
  return sent;
}

// the helper (compile option helper) is outside the team: no case gives it a brief, so
// it gets this one, unless the briefs name it
const HELPER_BRIEF = { goal: 'You are outside this team. A role that could not decide asks you, with its reason and its facts.',
  rules: 'Choose one: stop (the process cannot go on honestly; the program tells every role), or redo from an earlier step ' +
    '(the role that sent it does it again, told what went wrong). Redo when that step\'s sender may hold what is missing: ' +
    'a sender never asked again may know more now than when it sent the step (a fact confirmed later, a part it left out). ' +
    'Stop when every sender that could hold it was already asked again and answered without it, or when no role could ' +
    'hold it. Trust the program\'s record of who was asked again over a role\'s account. Add no facts of your own.',
  material: '' };
const helperBrief = (session, role) => (Object.values(session.notices || {}).some((n) => n.helper && n.by === role) ? HELPER_BRIEF : undefined);

function systemPrompt(session, role, briefs = {}, shared = '') {
  return prompts.system(session, role, briefs[role] || helperBrief(session, role), shared);
}
async function run({ session, briefs = {}, shared = '', backend, maxSteps, onStep = () => {}, refereeSettings,
  // the program takes every routing decision (a decision whose branches all have "if"); the compiler has
  // checked that exactly one branch holds for any values. STJP_AUTO_BRANCH=off asks the deciding role instead,
  // with the branches whose condition is false closed (the earlier behaviour)
  autoBranch: auto = process.env.STJP_AUTO_BRANCH !== 'off', turnTimeout = null }) {
  session.turns = session.turns || [];
  const budget = maxSteps ?? defaultMaxSteps(session);
  if (!Number.isSafeInteger(budget) || budget < 1) throw new Error('maxSteps must be a positive integer');
  const ref = refereeSettings !== undefined ? refereeSettings : referee.settings();
  const ctx = { session, shared, budget, shown: {}, usage: {}, agents: {}, briefs, referee: ref, conflicts: new Map(), autoBranch: auto,
    turnTimeout: turnTimeout ?? turnTimeoutMs() };
  if (ref) session.referee = { kind: ref.kind, threshold: ref.threshold };
  for (const r of session.roles) { ctx.shown[r] = new Set(); ctx.usage[r] = zeroUsage(); }
  ctx.agent = async (role) => {
    if (!ctx.agents[role]) ctx.agents[role] = await backend.open(role, systemPrompt(session, role, briefs, shared));
    return ctx.agents[role];
  };
  const started = Date.now();
  let outcome = 'complete';
  let error = null;
  try {
    if (backend.preflight) await backend.preflight(session);
    for (;;) {
      const st = engine.status(session);
      if (st.complete) break;
      if (st.stuck) { outcome = 'stalled'; break; }
      const cycle = livelock(session);
      if (cycle) {
        outcome = 'livelock';
        error = `the roles repeated [${cycle.join(', ')}] ${LOOP_REPEATS} times in a row with no other message`;
        break;
      }
      if (session.step >= budget) { outcome = 'step_limit'; error = `${budget} messages without completing`; break; }
      const wave = st.frontier.map((f) => f.role);
      // every role of the wave finishes before anything is decided, so no turn changes the
      // session after the run ended
      const settled = await Promise.allSettled(wave.map((role) => playTurn(ctx, role)));
      const failed = settled.find((x) => x.status === 'rejected');
      if (failed) throw failed.reason;
      const results = settled.map((x) => x.value);
      if (session.step >= budget && !engine.status(session).complete) {
        outcome = 'step_limit'; error = `${budget} messages without completing`; onStep(session); break;
      }
      // every role that stopped in this wave is recorded; the first stop decides the outcome
      const blockedAll = results.filter((r) => r && r.stop);
      const stop = results.find((r) => r && r.undecided);
      if (stop) {
        for (const b of blockedAll) session.log.push({ kind: 'stop', role: b.stop.role, outcome: 'blocked', reason: b.stop.reason, options: b.stop.options });
        outcome = 'undecided';
        error = confidence.describe(stop.undecided);
        session.undecided = { ...stop.undecided, relayed: playUndecided(session, stop.undecided, error, budget) };
        if (session.step >= budget && !engine.status(session).complete) {
          outcome = 'step_limit'; error = `${budget} messages without completing`;
        }
        onStep(session);
        break;
      }
      if (blockedAll.length) {
        const { role, reason } = blockedAll[0].stop;
        const relayed = playUndecided(session, blockedAll[0].stop, `${role} stopped the process: ${reason}`, budget);
        outcome = relayed ? 'unresolved' : 'blocked';
        error = blockedAll.map((b) => `${b.stop.role}: ${b.stop.reason}`).join('; ');
        session.stop = { role, reason, outcome, relayed, options: blockedAll[0].stop.options, others: blockedAll.slice(1).map((b) => b.stop) };
        session.log.push({ kind: 'stop', role, outcome, reason, options: blockedAll[0].stop.options });
        for (const b of blockedAll.slice(1)) session.log.push({ kind: 'stop', role: b.stop.role, outcome: 'blocked', reason: b.stop.reason, options: b.stop.options });
        onStep(session);
        break;
      }
      onStep(session);
    }
  } catch (e) {
    outcome = e.connectionFailure ? 'connection_failed' : e.unfitWorkflow ? 'unfit_workflow' : 'role_failed';
    error = e.message;
    if (e.failure) session.failure = e.failure;
    if (e.connectionFailure) {
      session.connectionFailure = e.diagnostic;
      session.failure = { role: e.diagnostic.role, step: session.step,
        state: session.states[e.diagnostic.role] ?? null, cause: e.message };
      session.log.push({ kind: 'connection_error', ...e.diagnostic });
    }
  } finally {
    await Promise.all(Object.values(ctx.agents).map((a) => a.close().catch(() => {})));
  }
  const honestStop = outcome === 'undecided' || outcome === 'unfit_workflow' ? null : honestStopOf(session, outcome);
  if (honestStop) {
    const reason = honestStop.note || honestStop.payload;
    const later = outcome === 'complete' ? null : { outcome, error, stop: session.stop || null };
    outcome = 'unresolved';
    error = `${honestStop.from}: ${reason}` + (later ? `; afterwards ${later.outcome}${later.error ? `: ${later.error}` : ''}` : '');
    session.stop = { role: honestStop.from, reason, outcome, relayed: 0, branch: honestStop.label, ...(later ? { later } : {}) };
    session.log.push({ kind: 'stop', role: honestStop.from, outcome, reason });
  }
  const total = Object.values(ctx.usage).reduce((t, u) => addUsage(t, u), zeroUsage());
  session.run = { outcome, error, maxSteps: budget, noAction: session.noAction || 0, undecided: session.undecided || null,
    ...(session.connectionFailure ? { connectionFailure: session.connectionFailure } : {}),
    stop: session.stop || null, failure: failureOf(session, outcome, error),
    rejections: session.log.filter((e) => e.kind === 'reject').length,
    routes: session.log.filter((e) => e.kind === 'route').map(({ kind, ...r }) => r),
    seconds: Math.round((Date.now() - started) / 1000), usage: ctx.usage, total };
  return session.run;
}

module.exports = { LOOP_REPEATS, MAX_RETRIES, blockedIn, closedFor, endTurn, turnTimeoutMs, defaultMaxSteps, lastFed, livelock, noticeText, redoClosed, systemPrompt, run };
