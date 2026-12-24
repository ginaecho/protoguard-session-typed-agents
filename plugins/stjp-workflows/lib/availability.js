'use strict';
// Path availability: no role is left without an honest way forward (the file is availability.js).
//
// Checked on every role's projected state machine (nuScr's EFSM) of a compiled protocol, at every state where the
// role itself must act (it writes a message or chooses a branch). The program's own sends (relays, routing notices,
// the copies of a notice) are not the role's turns. For every such state q, and every way of reaching it (the last
// message the role received on the way):
//
//   A1  an honest move: the role can say it cannot decide, or cannot send yet (an honest notice of the protocol);
//   A2  not a dead end: when the role received a message before q from a role that may be asked again (not an
//       outcome, rounds left), the honest move is a redo that asks exactly that sender, the one the ledger shows,
//       and on every path after it the role receives the restated message, or is told of an honest stop;
//       With returnInput, every input of the action (each message received since the role last sent one) can go
//       back to its sender as not accepted, with the reason;
//   A3  bounded: after the honest move, every path of the role reaches, without a cycle, either the choice again
//       or an end of the protocol, and a redo chain has at most its declared rounds.
//
// A plain honest stop is allowed, and counted by its reason, when there is no one to ask or the bound is reached:
// nothing was received; the last message is an outcome (it is never asked again); the redo rounds are used up, or
// the role is inside a redo already; the role is the feeder asked to restate; the decision repeats a loop (the
// loop bound is its limit); or the message belongs to a branch the role has just chosen (the redo was offered at
// that choice); the helper was consulted on this path already (once per site). Asking the helper is a way forward. A state without an
// honest move is allowed when the author said so (a message with "can_fail": false or "not_yet": false, a decision
// with "not_decided": false); it is counted, not hidden.

function classify(analysis) {
  const notices = analysis.notices || {};
  const relays = analysis.relays || {};
  const stops = analysis.stopMarks || {};
  return (l) => {
    if (relays[l] || stops[l]) return 'program';     // the program relays a stop and delivers the interim result
    const n = notices[l];
    if (!n) return 'message';
    if (n.route) return 'program';
    if (n.kind) return 'honest';
    if (n.guards) return 'guard';
    return 'branch';
  };
}

function outgoing(efsm) {
  const out = new Map(efsm.states.map((s) => [s, []]));
  for (const t of efsm.transitions) (out.get(t.src) || out.set(t.src, []).get(t.src)).push(t);
  return out;
}

// the labels a state was entered with by a send: the next sends of the same label are the program's copies
function incomingSends(efsm) {
  const inc = new Map();
  for (const t of efsm.transitions) if (t.dir === 'send') (inc.get(t.dst) || inc.set(t.dst, new Set()).get(t.dst)).add(t.label);
  return inc;
}

// a state entered only by the role's own choice (a branch, a "can be sent" or an honest notice, or their copies):
// its message is the rest of the move the role just made, not a new action (the menu's chain, the schema form's move)
function chainStates(efsm, kind) {
  const all = new Map();
  for (const t of efsm.transitions) (all.get(t.dst) || all.set(t.dst, []).get(t.dst)).push(t);
  const chain = new Set();
  for (const [q, ts] of all) if (ts.every((t) => t.dir === 'send' && ['branch', 'guard', 'honest'].includes(kind(t.label)))) chain.add(q);
  return chain;
}

// a state is the role's own turn when it has a send the role writes or chooses (not a copy, not the program's). A copy
// is the same notice to the next role; a bounded branch tells the other roles by an Info label of the same branch (so
// that its budget counts the branch once), which is a copy too
function roleSends(q, out, inc, kind, notices = {}) {
  const copies = inc.get(q) || new Set();
  const branches = new Set([...copies].map((l) => notices[l] && notices[l].branch).filter(Boolean));
  return (out.get(q) || []).filter((t) => t.dir === 'send' && kind(t.label) !== 'program' && !copies.has(t.label) &&
    !(notices[t.label] && branches.has(notices[t.label].branch)));
}

// what the author exempted: messages that can always be sent, decisions that can always be made
function exemptions(workflow) {
  const labels = new Set();
  const whens = new Set();
  const loops = new Set();                 // decisions whose branches repeat a loop: the loop bound is their limit
  const repeats = (steps) => (Array.isArray(steps) ? steps : []).some((s) => s && (s.repeat || (s.decision && (s.decision.branches || []).some((b) => repeats(b.steps)))));
  (function walk(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      if (s && s.message) {
        if (s.message.can_fail === false || s.message.not_yet === false) labels.add(String(s.message.label));
        walk(s.message.not_yet);
      } else if (s && s.decision) {
        if (s.decision.not_decided === false) for (const b of s.decision.branches || []) whens.add(`${s.decision.by}|${b.when}`);
        if ((s.decision.branches || []).some((b) => repeats(b.steps))) for (const b of s.decision.branches || []) loops.add(`${s.decision.by}|${b.when}`);
        for (const b of s.decision.branches || []) walk(b.steps);
        walk(s.decision.not_decided);
      } else if (s && s.loop) walk(s.loop.steps);
    }
  })(workflow ? workflow.steps : []);
  return { labels, whens, loops };
}

// message labels keep their name in the protocol (only notices are numbered, and they are read from `notices`)
const plain = (l) => String(l);

function check(analysis, { workflow = null, outcomes = null } = {}) {
  const kind = classify(analysis);
  const notices = analysis.notices || {};
  const restated = analysis.restatements || {};           // restatement label -> the label it restates
  const isOutcome = (l) => Boolean(outcomes) && (outcomes.includes(l) || outcomes.includes(plain(l)));
  const ex = exemptions(workflow);
  const report = { states: 0, contexts: 0, honest: 0, redo: 0, plainStop: { nothing_received: 0, outcome_feeder: 0,
    rounds_used: 0, inside_redo: 0, restating: 0, loop_decision: 0, after_choice: 0, after_helper: 0, helper: 0 }, exempt: 0, initiator: 0, chain: 0, violations: [] };
  const seenState = new Set();

  for (const role of Object.keys(analysis.efsms || {})) {
    const E = analysis.efsms[role];
    const out = outgoing(E);
    const inc = incomingSends(E);
    const accepting = new Set(E.accepting || []);
    const chain = chainStates(E, kind);
    const turn = (q) => roleSends(q, out, inc, kind, analysis.notices || {});
    // the most redo requests a path may hold (every redo branch carries the rounds it belongs to)
    const roundCap = Math.max(0, ...Object.values(notices).filter((n) => n.redo).map((n) => n.redo.of));
    // forward exploration: (state, last received {from, label} or null, restated rounds per label)
    const start = { q: E.initial, last: null, rounds: {}, inputs: [], helped: false };
    const key = (c) => `${c.q}|${c.last ? `${c.last.from}>${c.last.label}` : '-'}|${JSON.stringify(c.rounds)}|${c.inputs.map((x) => `${x.from}>${x.label}`).join(',')}|${c.helped}`;
    const seen = new Set([key(start)]);
    const todo = [start];
    while (todo.length) {
      const c = todo.pop();
      const sends = turn(c.q);
      if (sends.length) check1(role, c, sends);
      for (const t of out.get(c.q) || []) {
        let n;
        // the helper was consulted on this path (its decision, or this role's request to it): a re-run follows, once
        const helped = c.helped || Boolean(notices[t.label] && (notices[t.label].helper || notices[t.label].asksHelper));
        if (t.dir === 'receive') {
          const orig = restated[plain(t.label)] || restated[t.label];
          const rounds = orig ? { ...c.rounds, [orig]: (c.rounds[orig] || 0) + 1 } : c.rounds;
          // a redo loop (the loop encoding) repeats only within the path's rounds: the runtime's budget ends it there
          if (orig && Object.values(rounds).reduce((a, b) => a + b, 0) > roundCap) continue;
          // the ledger's last message is a business message: notices and the program's relays are not fed by a role
          const fed = kind(t.label) === 'message';
          const got = { from: t.peer, label: plain(t.label), restates: orig || null };
          n = { q: t.dst, last: fed ? got : c.last, rounds, helped,
            inputs: fed ? [...c.inputs.filter((x) => !(x.from === got.from && (x.restates || x.label) === (orig || got.label))), got] : c.inputs };
        } else n = { q: t.dst, last: c.last, rounds: c.rounds, helped, inputs: kind(t.label) === 'message' ? (c.last ? [c.last] : []) : c.inputs };
        const k = key(n);
        if (!seen.has(k) && seen.size < 200000) { seen.add(k); todo.push(n); }
      }
    }

    function check1(r, c, sends) {
      const sk = `${r}|${c.q}`;
      if (!seenState.has(sk)) { seenState.add(sk); report.states += 1; }
      report.contexts += 1;
      const honest = sends.filter((t) => kind(t.label) === 'honest');
      const business = sends.filter((t) => kind(t.label) !== 'honest');
      const where = { role: r, state: c.q, last: c.last, options: [...new Set(sends.map((t) => t.label))] };
      // A1
      if (!honest.length) {
        // the rest of a move just made (its honest moment was the choice), or a role that has received nothing yet
        // (it starts the process: there is no one to ask, and nothing to wait for)
        if (chain.has(c.q)) { report.chain += 1; return; }
        if (!c.last) { report.initiator += 1; return; }
        const exempt = business.every((t) => ex.labels.has(plain(t.label)) ||
          (notices[t.label] && ex.whens.has(`${notices[t.label].by}|${notices[t.label].when}`)));
        if (exempt) report.exempt += 1;
        else {
          const what = business.some((t) => restated[t.label]) ? 'restatement' : business.some((t) => kind(t.label) === 'branch') ? 'decision' : 'message';
          report.violations.push({ kind: 'A1', what, ...where, message: `${r} must act at state ${c.q} (${what}) and has no honest move` });
        }
        return;
      }
      report.honest += 1;
      // A2: who can be asked again
      const redos = honest.filter((t) => notices[t.label] && notices[t.label].redo);
      const last = c.last;
      const feeder = last && (last.restates || last.label);
      const roundsUsed = feeder ? (c.rounds[feeder] || 0) : 0;
      const maxRounds = Math.max(0, ...Object.values(notices).filter((n) => n.redo).map((n) => n.redo.of));
      let reason = null;
      const inRedo = Object.values(c.rounds).some((n) => n > 0);
      // the feeder asked to restate: its honest move is the plain stop (a restatement has no redo of its own)
      const ofWhat = (n) => n && (n.of || ((/^(\S+) not possible yet/.exec(String(n.when || '')) || [])[1]));
      const restating = honest.every((t) => restated[ofWhat(notices[t.label])]);
      const loopDecision = business.some((t) => notices[t.label] && ex.loops.has(`${notices[t.label].by}|${notices[t.label].when}`));
      // the honest move asks the helper, which may have the process redo from an earlier step: a way forward
      if (honest.some((t) => notices[t.label] && notices[t.label].asksHelper)) { report.plainStop.helper += 1; return; }
      if (restating) reason = 'restating';
      else if (c.helped) reason = 'after_helper';
      else if (loopDecision) reason = 'loop_decision';
      // the message of a branch the role has just chosen: the redo was offered at that choice
      else if (chain.has(c.q)) reason = 'after_choice';
      else if (!last) reason = 'nothing_received';
      else if (isOutcome(feeder)) reason = 'outcome_feeder';
      else if (last.restates && roundsUsed >= (maxRounds || roundsUsed)) reason = 'rounds_used';
      // the path's redo rounds are used up by other roles' redos (one budget per path, Coq comp k): the compiler marks it
      else if (honest.some((t) => notices[t.label] && notices[t.label].spent)) reason = 'rounds_used';
      // inside a redo the compiler adds no redo of its own: the number of re-asks on a path stays linear in the bound
      else if (inRedo) reason = 'inside_redo';
      // the runtime opens a redo only for the sender the ledger shows, and the plain stop (a fallback beside redo
      // branches) only when no redo fits: so on this path the role has the matching redo, or a plain stop
      const plainOpts = honest.filter((t) => !(notices[t.label] && notices[t.label].redo));
      // with returnInput the runtime opens a return for every input of the action, not only the last one received
      const fits = (t, x) => notices[t.label].redo.from === x.from && plain(notices[t.label].redo.label) === (x.restates || x.label);
      const match = redos.filter((t) => (last && fits(t, last)) || (notices[t.label].redo.input && c.inputs.some((x) => fits(t, x))));
      if (reason && !match.length) {
        if (plainOpts.length) { report.plainStop[reason] += 1; return; }
        report.violations.push({ kind: 'A1', what: 'closed', ...where, message: `${r} has only redo options here and none fits the ledger (${reason}): no honest move is open` });
        return;
      }
      if (!match.length) {
        report.violations.push({ kind: 'A2', ...where, message: redos.length
          ? `${r} last received ${feeder} from ${last.from}, but no redo option asks ${last.from} for it (options: ${redos.map((t) => t.label).join(', ')})`
          : `${r} last received ${feeder} from ${last.from} and can only stop: a dead end` });
        return;
      }
      report.redo += 1;
      // input not accepted: every input of this action (received since the role last sent) can go back to its sender
      // (inside a redo only the chain's own feeder is asked again: the rounds stay linear, as for every redo)
      if (redos.some((t) => notices[t.label].redo.input) && !inRedo) {
        for (const x of c.inputs) {
          const what = x.restates || x.label;
          if (isOutcome(what)) continue;
          if (!redos.some((t) => notices[t.label].redo.from === x.from && notices[t.label].redo.label === what)) {
            report.violations.push({ kind: 'A2', ...where, message: `${r} received ${what} from ${x.from} before this action and cannot return it` });
          }
        }
      }
      // A2 (path) and A3: after the matching redo move, the role receives the restatement before an end, with no cycle
      for (const t of match) {
        // the message this redo asks for (with returnInput, any input of the action, not only the last one)
        const want = plain(notices[t.label].redo.label); const asked = notices[t.label].redo.from;
        // every path brings the restated message back, or the role is told of an honest stop (the feeder could
        // not restate, or a later stop): either the choice comes again, or the process ends honestly
        const told = (u) => kind(u.label) === 'honest' || kind(u.label) === 'program';
        const res = follow(t.dst, (u) => u.dir === 'receive' && ((u.peer === asked && restated[u.label] === want) || told(u)));
        if (res === 'cycle') report.violations.push({ kind: 'A3', ...where, message: `after ${t.label}, ${r}'s path has a cycle before the redo comes back` });
        else if (res !== 'found') report.violations.push({ kind: 'A2', ...where, message: `after ${t.label}, ${r} reaches an end without receiving ${want} again from ${asked}` });
        const n = notices[t.label].redo;
        if (n.round > n.of) report.violations.push({ kind: 'A3', ...where, message: `${t.label} is round ${n.round} of ${n.of}` });
      }
    }

    // from state s, every path either meets `goal` or ends; 'found' when every path meets it before an end
    function follow(s, goal) {
      const stack = [[s, new Set([s])]];
      let ended = false;
      while (stack.length) {
        const [q, path] = stack.pop();
        const ts = out.get(q) || [];
        if (!ts.length || (accepting.has(q) && !ts.length)) { ended = true; continue; }
        for (const u of ts) {
          if (goal(u)) continue;
          if (path.has(u.dst)) return 'cycle';
          stack.push([u.dst, new Set([...path, u.dst])]);
        }
      }
      return ended ? 'ended' : 'found';
    }
  }
  report.ok = report.violations.length === 0;
  return report;
}

module.exports = { check, classify, exemptions };
