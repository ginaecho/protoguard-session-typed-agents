'use strict';
// The workflow compiler: a team workflow in JSON (steps of message / decision / loop /
// repeat / work) -> a nuScr global protocol, by code, with no LLM. The host writes the JSON;
// nuScr then validates the result once. Steps:
//   1. check the workflow (roles, self-messages, loop names, empty decisions)
//   2. flatten to tail form: whatever follows a decision or loop is copied into every
//      branch / every loop exit (nuScr accepts choices and loops only in tail position)
//   3. bounds: each branch that always leads back to its loop gets a bounded first message
//   4. notices: at each choice, a role whose behaviour differs between branches and cannot
//      be merged (full merge, as nuScr does) gets a branch notice from the chooser, first
//      in the branch; the chooser always sends first, with labels distinct per branch.
//      A loop a role takes no part in ends for that role (nuScr projects it to end), so its
//      "continue" does not keep the role's branches apart (option light, on by default)
//   5. emit Scribble text with `// @max` comments
// Workflow format (what the host writes):
//   {"workflow_name": "...", "steps": [STEP, ...]}
//   STEP = {"message":  {"from": "A", "to": "B", "label": "Name", "content": "what it carries"}}
//        | {"decision": {"by": "A", "branches": [{"when": "condition", "steps": [STEP, ...]}, ...]}}
//        | {"loop":     {"name": "L", "max": 3, "steps": [STEP, ...]}}   (max: rounds a repeat may run; default 3)
//        | {"repeat":   "L"}
//        | {"work":     {"by": "A", "what": "work done without messaging"}}
// Honest options (a role must never be forced to guess; see withHonestOptions):
//   decision: "not_decided": [STEP, ...] what happens when the decider cannot decide honestly
//             (for example ask for a re-check, then repeat); default: the process ends.
//             "not_decided": false leaves the decision without that branch.
//   message:  "can_fail": true for a message that records or confirms a fact (a receipt, a
//             classification, an approval): its sender may answer "<Label>NotYet" instead;
//             "not_yet": [STEP, ...] says what follows (default: the process ends).
//   A stop branch with no steps of its own still delivers what is known: the decider tells the
//   process's final producer why, and the final producer sends an interim result, marked
//   unresolved, to the final recipient (every path of a stop branch that ends the process ends
//   with that interim result; the runtime reads it as the mark of an honest stop).
//   "result": {"from": A, "to": B} names that pair;
//   decision: "recheck": true gives this one decision the re-check of the recheck option below (the
//             simulation-guided extension sets it, lib/extend.js); the re-sent message is marked as a
//             restatement of the first (compile's "restatements"), with the same fields and checks
//   by default the sender of the workflow's last message delivers it to the role that started the
//   process (in a decision, its first branch: give "result" when that is not right).
// Rules (every "must" of the intent, checked on every path of the workflow):
//   "rules": [{"rule": "text", "enforced_by": ["Label", ...], "after": "Label", "before": "Label"}]
//   - no after/before: every path that completes the process sends one of enforced_by
//   - after X: every path that sends X and completes also sends one of enforced_by after X
//     (after every occurrence of X: a retry that sends X again needs the step again)
//   - before Y: no path sends Y before one of enforced_by
//   Paths that end through a "not decided" or "not yet" stop are exempt.

// the largest protocol the compiler writes; past it nuScr cannot check it in reasonable time
const MAX_PROTOCOL_LINES = 8000;
const MAX_PROTOCOL_BYTES = 400 * 1024;
const TOO_BIG = 'the workflow expands too much: its protocol would be over ' +
  `${MAX_PROTOCOL_LINES} lines or ${MAX_PROTOCOL_BYTES / 1024} KB, more than nuScr can check. It expands because the ` +
  'steps after a decision are copied into every branch, and a loop inside another loop is copied once per round. ' +
  'Each can_fail message adds a decision, so can_fail messages and decisions inside nested loops multiply it most. ' +
  'Use fewer can_fail messages (only where a fact may really be missing), a smaller loop max, or fewer decisions inside loops.';
const facts = require('./facts');
const programRoles = require('./program-roles');
const routing = require('./routing');
class CompileError extends Error {}
class MergeFail extends Error {}
const IDENT = /^[A-Za-z][A-Za-z0-9_]*$/;
const KEYWORDS = new Set(['global', 'protocol', 'role', 'choice', 'at', 'or', 'rec', 'continue', 'from', 'to',
  'do', 'par', 'and', 'end', 'type', 'sig', 'aux', 'explicit', 'module', 'import', 'data', 'as', 'connect',
  'disconnect', 'with', 'by', 'calls', 'new', 'nested', 'interruptible', 'throws', 'catches']);
const pascal = (s) => String(s || '').replace(/[^A-Za-z0-9]+/g, ' ').trim().split(/\s+/).filter(Boolean)
  .map((w) => w[0].toUpperCase() + w.slice(1)).join('');
const STOP = new Set(['the', 'a', 'an', 'is', 'are', 'and', 'or', 'of', 'to', 'for', 'if', 'when', 'with', 'by',
  'on', 'in', 'at', 'be', 'it', 'its', 'has', 'have', 'all']);
function tagOf(when, i) {
  const words = String(when || '').replace(/[^A-Za-z0-9 ]+/g, ' ').split(/\s+/)
    .filter((w) => w && !STOP.has(w.toLowerCase()));
  const t = pascal(words.slice(0, 5).join(' '));
  return /^[A-Za-z]/.test(t) ? t : `Branch${i + 1}`;
}
const kindOf = (s) => (s && typeof s === 'object'
  ? ['message', 'decision', 'loop', 'repeat', 'work'].find((k) => k in s) : null);

const endsWithRepeat = (steps) => Array.isArray(steps) && steps.length > 0 && kindOf(steps[steps.length - 1]) === 'repeat';
const nonEmpty = (l) => Array.isArray(l) && l.length > 0;
// a branch repeats a loop it is inside of (a repeat whose loop is not defined within the branch): the loop's
// limit can close it
function repeatsOuter(steps, inner = new Set()) {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'repeat' && !inner.has(pascal(s.repeat))) return true;
    if (k === 'loop' && repeatsOuter(s.loop.steps, new Set([...inner, pascal(s.loop.name) || 'Loop']))) return true;
    if (k === 'decision' && ((s.decision.branches || []).some((b) => repeatsOuter(b.steps, inner)) ||
      repeatsOuter(s.decision.not_decided, inner))) return true;
    if (k === 'message' && repeatsOuter(s.message.not_yet, inner)) return true;
  }
  return false;
}
// a tail-form subtree with a `continue` to a loop outside it: some path goes back (a loop
// defined inside the subtree does not count; its paths still end the process when they leave it)
const hasContinue = (n, inside = new Set()) => (n.t === 'msg' ? hasContinue(n.next, inside)
  : n.t === 'choice' ? n.branches.some((b) => hasContinue(b.g, inside))
    : n.t === 'rec' ? hasContinue(n.body, new Set([...inside, n.name])) : n.t === 'continue' && !inside.has(n.name));
// a tail-form subtree with a path that reaches the end of the process
const hasEnd = (n) => (n.t === 'msg' ? hasEnd(n.next) : n.t === 'choice' ? n.branches.some((b) => hasEnd(b.g))
  : n.t === 'rec' ? hasEnd(n.body) : n.t === 'end');
// an honest branch that really stops (and so is exempt from "must happen" rules, and ends a run unresolved)
const stopsHere = (b) => Boolean(b.honest && b.end && !hasContinue(b.g));
const plainLabel = (raw) => {
  const l = String(raw || '');
  if (IDENT.test(l) && !KEYWORDS.has(l)) return l;
  const s = pascal(l) || 'Msg';
  return /^[A-Za-z]/.test(s) ? s : `M${s}`;
};

// the labels that are outcomes of the mechanism: the workflow's "outcomes" and every label code requires to be one
// (lib/extend.js requiredOutcomes: cited by a rule, ending a path, or named as an effect: pay, approve, ship...);
// declaring more is safe, so the union is used
function effectsOf(workflow) {
  const { effectOutcomes } = require('./extend');
  return effectOutcomes(workflow);
}

function outcomesOf(workflow) {
  const { requiredOutcomes } = require('./extend');
  const declared = Array.isArray(workflow.outcomes) ? workflow.outcomes.map((l) => plainLabel(l)) : [];
  return new Set([...declared, ...requiredOutcomes(workflow).required.map((r) => r.label)]);
}

// the first message a list sends (a "can be sent" choice is its message)
function firstMessageOf(steps) {
  const s = (Array.isArray(steps) ? steps : [])[0];
  if (!s) return null;
  if (s.message) return s.message;
  const d = s.decision;
  const sent = d && (d.branches || []).find((b) => b.guards);
  return sent ? firstMessageOf(sent.steps) : null;
}

// a "repeat" anywhere in the steps (in a branch, a "not yet" or "not decided" list), not inside a loop of their own
function hasRepeat(steps) {
  return (Array.isArray(steps) ? steps : []).some((s) => {
    const k = kindOf(s);
    if (k === 'repeat') return true;
    if (k === 'decision') return (s.decision.branches || []).some((b) => hasRepeat(b.steps)) || hasRepeat(s.decision.not_decided);
    return k === 'message' && hasRepeat(s.message.not_yet);
  });
}

// a decision anywhere in the steps that asks for its own re-check ("recheck": true)
function asksRecheck(steps) {
  return (Array.isArray(steps) ? steps : []).some((s) => {
    const k = kindOf(s);
    if (k === 'loop') return asksRecheck(s.loop.steps);
    if (k === 'decision') {
      return s.decision.recheck === true || (s.decision.branches || []).some((b) => asksRecheck(b.steps)) ||
        asksRecheck(s.decision.not_decided);
    }
    return k === 'message' && asksRecheck(s.message.not_yet);
  });
}

// A copy of the workflow with the honest options written into its design, so that nuScr
// validates them with the rest and every role's contract shows them:
//   - every decision gets one more branch, "not decided" (unless "not_decided": false); its
//     steps are the decision's "not_decided" list, and without a repeat it ends the process
//   - a message with "can_fail": true becomes a choice of its sender: send it, or
//     "<Label>NotYet" (steps: the message's "not_yet" list; without a repeat the process ends)
// the last message of a list of steps (in a decision, the first branch that has one; the
// "not decided" list only when no branch has one)
function lastMessage(steps) {
  for (let i = (Array.isArray(steps) ? steps.length : 0) - 1; i >= 0; i--) {
    const s = steps[i]; const k = kindOf(s);
    if (k === 'message') return s.message;
    if (k === 'loop') { const m = lastMessage(s.loop.steps); if (m) return m; }
    if (k === 'decision') {
      for (const b of s.decision.branches || []) { const m = lastMessage(b.steps); if (m) return m; }
      const m = lastMessage(s.decision.not_decided); if (m) return m;
    }
  }
  return null;
}

// the first message of a list of steps (in a decision, its first branch that has one)
function firstMessage(steps) {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'message') return s.message;
    const inner = k === 'loop' ? [s.loop.steps] : k === 'decision' ? (s.decision.branches || []).map((b) => b.steps) : [];
    for (const l of inner) { const m = firstMessage(l); if (m) return m; }
  }
  return null;
}

// who delivers the process result to whom: the workflow's "result"; else the sender of its last
// message delivers it to the role that started the process (who asked for it), or to the last
// message's receiver when the starter sends that last message
function resultOf(workflow) {
  const r = workflow && workflow.result;
  if (r && typeof r.from === 'string' && typeof r.to === 'string' && r.from !== r.to) return { from: r.from, to: r.to };
  const m = lastMessage(workflow && workflow.steps);
  if (!m || m.from === m.to) return null;
  const starter = firstMessage(workflow && workflow.steps);
  return { from: m.from, to: starter && starter.from !== m.from ? starter.from : m.to };
}

function labelsOf(steps, out = new Set()) {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'message') out.add(plainLabel(s.message.label));
    if (k === 'loop') labelsOf(s.loop.steps, out);
    if (k === 'decision') {
      (s.decision.branches || []).forEach((b) => labelsOf(b.steps, out));
      if (Array.isArray(s.decision.not_decided)) labelsOf(s.decision.not_decided, out);
    }
    if (k === 'message' && Array.isArray(s.message.not_yet)) labelsOf(s.message.not_yet, out);
  }
  return out;
}

// the names of every loop in a list of steps (as the compiler writes them)
function loopNamesIn(steps, out = new Set()) {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'loop') { out.add(pascal(s.loop.name) || 'Loop'); loopNamesIn(s.loop.steps, out); }
    if (k === 'decision') {
      (s.decision.branches || []).forEach((b) => loopNamesIn(b.steps, out));
      if (Array.isArray(s.decision.not_decided)) loopNamesIn(s.decision.not_decided, out);
    }
    if (k === 'message' && Array.isArray(s.message.not_yet)) loopNamesIn(s.message.not_yet, out);
  }
  return out;
}

// What each role may have received last, just before every message and decision of a workflow:
// a walk over all paths (loops until nothing new comes back from a repeat). A state maps a role
// to the keys (`from>Label`) of the messages it may have received last; NOTHING: maybe none yet.
// Returns { before: step object -> state, msgs: key -> message }.
const NOTHING = '';
// inputs: the messages a role received since it last sent one (every input of its next action), or else the last one
function inbound(steps, { inputs = false } = {}) {
  const before = new WeakMap(); const msgs = new Map();
  const join = (a, b) => {
    if (!a) return b;
    if (!b) return a;
    const out = new Map();
    for (const r of new Set([...a.keys(), ...b.keys()])) out.set(r, new Set([...(a.get(r) || [NOTHING]), ...(b.get(r) || [NOTHING])]));
    return out;
  };
  const sig = (st) => (st ? [...st].map(([r, s]) => `${r}:${[...s].sort().join(',')}`).sort().join(';') : '-');
  const record = (obj, st) => before.set(obj, join(before.get(obj), st));
  function flow(list, st, loops) {
    for (const s of Array.isArray(list) ? list : []) {
      if (!st) return null;                // nothing reaches this step
      const k = kindOf(s);
      if (k === 'message') {
        const m = s.message || {};
        record(m, st);
        if (Array.isArray(m.not_yet)) flow(m.not_yet, st, loops);   // its own end or repeat
        const key = `${m.from}>${plainLabel(m.label)}`;
        msgs.set(key, m);
        st = new Map(st);
        if (inputs) {
          // a role's inputs: what it received since it last sent, or else the last message it received
          const had = [...(st.get(m.to) || [NOTHING])].filter((k2) => k2 !== NOTHING);
          st.set(m.to, new Set([...had, key]));
          st.set(`${m.to}#last`, new Set([key]));
          st.set(m.from, new Set(st.get(`${m.from}#last`) || [NOTHING]));   // the sender acted: its inputs start again
        } else st.set(m.to, new Set([key]));
      } else if (k === 'decision') {
        const d = s.decision || {};
        record(d, st);
        let out = null;
        for (const b of Array.isArray(d.branches) ? d.branches : []) out = join(out, flow(b.steps, st, loops));
        if (Array.isArray(d.not_decided)) flow(d.not_decided, st, loops);   // ends, or repeats
        st = out;
      } else if (k === 'loop') {
        const frame = { name: pascal(s.loop.name) || 'Loop', back: null };
        let out = null;
        for (let guard = 0; guard < 50; guard++) {
          const was = sig(frame.back);
          out = flow(s.loop.steps, join(st, frame.back), [...loops, frame]);
          if (sig(frame.back) === was) break;
        }
        st = out;
      } else if (k === 'repeat') {
        const target = [...loops].reverse().find((f) => f.name === pascal(s.repeat));
        if (target) target.back = join(target.back, st);
        return null;
      }
    }
    return st;
  }
  flow(steps, new Map(), []);
  return { before, msgs };
}

// the honest options the compiler adds by itself (see withHonestOptions); compile takes the same
// keepIndependent (off): a stop with no steps of its own would still run the later steps that do not
//   depend on what stopped by message order (see independentSteps). Off because message order does not
//   show meaning: on the real workflows it kept "goods received" notices after a goods receipt that
//   stopped, and payout orders after an approval that was not decided. Ordering independent work first
//   is the workflow author's job (the skill says so).
// redo: how many times a role that cannot decide (or cannot send yet) may ask the role that fed it to send that
//   message again before the process stops honestly; 0 turns it off. A
//   workflow's own "redo": n overrides it, and a decision's "recheck": true asks for at least one round. The
//   environment variable STJP_REDO sets the default (STJP_REDO=0: no redo, the plain honest stop as before).
const HONEST_DEFAULTS = { autoNotYet: false, recheck: false, keepIndependent: false, restateNotYet: false, returnInput: false,
  // redoScope 'outcomes': no feeder whose message is an outcome (declared, or cited by a rule; minus "not_outcomes") is asked
  //   again: the same set the stop check of `stjp plan` keeps, over-declaring being
  //   safe (Theorem 6). 'effects' narrows it to the labels whose head word is an effect: a guess by name, opt-in only
  // redoEncoding 'copy': a redo copies the decision with everything after it (a tree, linear in the rounds per
  //   decision, but growing with every decision downstream); 'loop': the decision sits in a bounded loop, the redo
  //   branch repeats it, and the rest of the process appears once; all redo loops share one budget (the path's rounds)
  helper: null, redoScope: 'outcomes', redoEncoding: 'copy',
  get redo() { const n = Number(process.env.STJP_REDO); return process.env.STJP_REDO !== undefined && Number.isInteger(n) && n >= 0 ? n : 2; } };

// autoNotYet: a message whose sender may have received something earlier on its path is
//   can_fail unless it says "not_yet": false or "can_fail": false
// redo (with recheck, its one-round form): a role's judgement (a decision without "if" and without
//   "not_decided") and a message that may not be sendable yet get, in place of a plain honest stop, a bounded redo:
//     - its feeders are every message that can be the last one the role received before that point, one per path
//       (the inbound analysis: every sender and label it may be); a feeder whose label is an outcome (declared in
//       "outcomes", or required by code: lib/extend.js requiredOutcomes) is never asked again: a restated outcome
//       would be a second payment or a second approval, outside the mechanism's outcomes;
//     - per feeder one "not decided" (or "not yet") branch: the role asks that feeder for the message again
//       (sent by the program), the feeder restates it (the same fields and checks), and the role is asked again;
//     - at most `redo` rounds; in the last one the branch is the plain honest stop, so the process ends honestly
//       (interim result to the final recipient) and never loops;
//     - the runtime opens only the branch of the feeder that actually fed the role, read from the ledger
//       (notices[label].redo = {from, label}); the others are closed.
//   Each redo path is a deliberation in the sense of the design: no outcome inside, back to the same
//   decision; stjp plan checks that by conservative.check in outcome mode (stage 3, stopFindings).
//   When some path reaches the point with nothing received, or no feeder is left, the plain honest stop stays.
//   Decisions inside a redo copy get no redo of their own (the protocol stays linear in the bound).
// restateNotYet (off): the feeder asked to restate its message may answer that it cannot yet; the process then
//   stops honestly (interim result to the final recipient), with no redo of its own, so the bound stays linear.
//   With autoNotYet it makes every action of a role carry an honest move.
// origin (a WeakMap, for the rule repair): branch / message objects -> where they are in the JSON
function withHonestOptions(workflow, { autoNotYet = HONEST_DEFAULTS.autoNotYet, recheck = HONEST_DEFAULTS.recheck,
  keepIndependent = HONEST_DEFAULTS.keepIndependent, redo = HONEST_DEFAULTS.redo,
  restateNotYet = HONEST_DEFAULTS.restateNotYet, returnInput = HONEST_DEFAULTS.returnInput, helper = HONEST_DEFAULTS.helper,
  redoScope = HONEST_DEFAULTS.redoScope, redoEncoding = HONEST_DEFAULTS.redoEncoding, origin = null } = {}) {
  const loops = redoEncoding === 'loop';
  const K = Number.isInteger(workflow.redo) && workflow.redo >= 0 ? workflow.redo : (Number.isInteger(redo) && redo >= 0 ? redo : 0);
  const rounds = (d) => Math.max(K, recheck || (d && d.recheck === true) ? 1 : 0);
  const outcomeLabels = rounds(null) > 0 || asksRecheck(workflow.steps) || helper ? outcomesOf(workflow) : new Set();
  // a feeder is never asked again when its message is an outcome (a restated payment could pay twice). By default
  // (redoScope 'outcomes') that is the set the stop check of `stjp plan` uses: declared, or cited by a rule, minus
  // "not_outcomes"; a request a rule cites (an ApprovalRequest) is asked again only when the intent lists it in
  // "not_outcomes". redoScope 'effects' (opt-in) narrows the set to the declared outcomes and the labels whose head
  // word is an effect: a guess by name, which misses an effect named otherwise (a GoodsReceipt). The helper's re-run
  // reuses the labels, so it keeps the wider set
  const effectLabels = !(rounds(null) > 0 || asksRecheck(workflow.steps)) ? new Set()
    : redoScope === 'outcomes' ? outcomesOf(workflow) : effectsOf(workflow);
  // the labels in that set only because a rule cites them (its enforced_by, or its condition: after / before): no effect
  // name, not declared, not ending a path. Whether asking for one again changes an outcome is the intent's to say, so
  // the redos they cost are reported (redoLost) and stjp plan / stjp run ask for "outcomes" or "not_outcomes"
  const conditionOnly = (() => {
    if (!effectLabels.size || redoScope !== 'outcomes') return new Set();
    const { requiredOutcomes, CONDITION, CITED } = require('./extend');
    const declared = new Set((Array.isArray(workflow.outcomes) ? workflow.outcomes : []).map((l) => plainLabel(l)));
    const effects = effectsOf(workflow);
    return new Set(requiredOutcomes(workflow).required.filter((r) => (r.why === CONDITION || r.why === CITED) && !declared.has(r.label) && !effects.has(r.label))
      .map((r) => r.label));
  })();
  const redoLost = new Map();
  const tracked = (obj, at) => { if (origin) origin.set(obj, at); return obj; };
  // tools and processes (v0.2) are played by code: a tool answers with its result and a process reports its outcome
  // (its time limit is its own honest stop), so they get no honest option of their own, and no one asks them for a
  // message again (a running job cannot be restated; a tool asked again returns the same data). An author's explicit
  // can_fail on their message stays as v0.2 has it
  const played = new Set(workflow.roles && typeof workflow.roles === 'object' && !Array.isArray(workflow.roles)
    ? Object.entries(workflow.roles).filter(([, v]) => v && (v.kind === 'tool' || v.kind === 'process')).map(([r]) => r) : []);
  // a routing decision is taken by the program; it keeps a "not decided"
  // path only for the program's own use: when a value it reads may be missing, when a loop limit can close a
  // branch, or when the workflow gives "not_decided" steps
  const missable = new Set();
  (function collect(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') {
        for (const [n, f] of Object.entries(facts.fieldsOf(s.message) || {})) if (f.may_be_missing) missable.add(`${plainLabel(s.message.label)}.${n}`);
        collect(s.message.not_yet);
      } else if (k === 'decision') { (s.decision.branches || []).forEach((b) => collect(b.steps)); collect(s.decision.not_decided); }
      else if (k === 'loop') collect(s.loop.steps);
    }
  })(workflow.steps);
  const routeNeedsStop = (d) => Array.isArray(d.not_decided) || (d.branches || []).some((b) => repeatsOuter(b.steps) || (() => {
    try { return facts.refsOf(b.if).some((r) => missable.has(r)); } catch (e) { return false; }
  })());
  const inb = autoNotYet || recheck || K > 0 || asksRecheck(workflow.steps) ? inbound(workflow.steps, { inputs: returnInput }) : null;
  const received = (m) => {
    const st = inb && inb.before.get(m); const s = st && st.get(m.from);
    return Boolean(s && [...s].some((k) => k !== NOTHING));
  };
  // every message that can be the last one `role` received before `at` (a decision or a message), one per
  // sender and label; [] when some path reaches `at` with nothing received, or a feeder is an outcome
  // the feeders that may be asked again; `partial` when on some path there is no one to ask (nothing received, or the
  // message is an outcome or the role's own): those paths keep the plain honest stop beside the redo branches
  // (lib/runtime.js opens it only when no redo branch fits the ledger)
  const feedersOf = (at, role) => {
    const st = inb && inb.before.get(at); const s = st && st.get(role);
    if (!s || !s.size) return [];
    const msgs = [...s].filter((k) => k !== NOTHING).map((k) => inb.msgs.get(k)).filter(Boolean);
    const ok = msgs.filter((m) => m.from !== role && !played.has(m.from) && !effectLabels.has(plainLabel(m.label)));
    for (const m of msgs) {                 // a redo left out only because a rule names the message as its condition
      const l = plainLabel(m.label);
      if (m.from !== role && !played.has(m.from) && conditionOnly.has(l)) redoLost.set(`${role}>${m.from}>${l}`, { role, from: m.from, label: l });
    }
    if (!ok.length) return [];
    ok.partial = s.has(NOTHING) || ok.length < msgs.length || msgs.length < s.size - (s.has(NOTHING) ? 1 : 0) ||
      // with returnInput the inputs are computed on the workflow, and a redo's restatement changes them on the run:
      // the plain stop stays as the fallback wherever the ledger may show none of them
      returnInput;
    return ok;
  };
  // a stop branch without steps still delivers an interim result to the final recipient
  const result = resultOf(workflow);
  const taken = labelsOf(workflow.steps);
  const fresh = (base) => { let l = base; let i = 2; while (taken.has(l)) l = `${base}${i++}`; taken.add(l); return l; };
  const UNRESOLVED = fresh('Unresolved');
  const INTERIM = fresh('InterimResult');
  const rechecks = new Map();             // feeding label -> its re-check labels
  const recheckLabels = (l) => {
    if (!rechecks.has(l)) {
      rechecks.set(l, returnInput ? { ask: fresh(`InputNotAccepted${l}`), again: fresh(`${l}Revised`) }
        : { ask: fresh(`Recheck${l}`), again: fresh(`${l}Rechecked`) });
    }
    return rechecks.get(l);
  };
  // the redo branches of a role that cannot go on at `at`: one per feeder, each asking it again and then `again(f)`
  // (the same decision or message, one round further, where only f fed it: the restated message came from f);
  // the last round keeps the plain honest stop (null here)
  // the redo rounds are one budget per path, as `comp k` of the design: `used` is the
  // number of redo requests on this path so far; every redo takes one, wherever it is, and a role inside another role's
  // redo copy keeps the rounds that are left (Coq ask_bound: at most k requests per decision on a run)
  const redoBranches = (role, feeders, used, max, again, honest, ofWhat) => {
    if (used >= max || !feeders.length) return null;
    const round = used;
    return Object.assign(feeders.map((f) => {
      const L = plainLabel(f.label);
      const { ask, again: resent } = recheckLabels(L);
      return {
        when: returnInput
          ? `input not accepted: ${L} goes back to ${f.from}, with the reason (round ${round + 1} of ${max})`
          : `${honest === 'not_yet' ? `${ofWhat} not possible yet` : 'not decided'}: ask ${f.from} for ${L} again (round ${round + 1} of ${max})`,
        steps: [
          { message: { from: role, to: f.from, label: ask, relay: true,
            content: returnInput ? `${role} does not accept ${L}, and says why: what is wrong or missing`
              : `${role} cannot go on yet and asks for ${L} again, checked` } },
          ...restated(f, L, resent, role, again),
        ],
        end: false, honest, tag: returnInput ? `InputNotAccepted` : honest === 'not_yet' ? `${ofWhat}NotYet` : 'NotDecided',
        redo: { from: f.from, label: L, round: round + 1, of: max, ...(returnInput ? { input: true } : {}) },
        ...(honest === 'not_yet' ? { of: ofWhat } : {}),
      };
    }), { partial: Boolean(feeders.partial) });
  };
  // the feeder's restatement, then the role asked again; with restateNotYet the feeder may say it cannot yet
  const restated = (f, L, resent, role, again) => {
    const msg = { message: { from: f.from, to: role, label: resent, restates: L,
      ...(f.fields ? { fields: f.fields } : {}), ...(Array.isArray(f.checks) ? { checks: f.checks } : {}),
      content: returnInput ? `${L} revised, answering the reason it was not accepted: ${String(f.content || '').slice(0, 160)}`
        : `${L} again, checked once more: ${String(f.content || '').slice(0, 160)}` } };
    if (!restateNotYet) return [msg, ...again(f)];
    const ny = interim(f.from);
    return [{ decision: { by: f.from, branches: [
      { when: `${resent} can be sent`, steps: [msg, ...again(f)], tag: `${resent}Sent`, guards: resent },
      { when: `${resent} not possible yet`, steps: ny, end: true, honest: 'not_yet', tag: `${resent}NotYet`, of: resent, nothingMore: true },
    ] } }];
  };
  const interim = (decider) => (!result ? [] : [
    ...(decider !== result.from ? [{ message: { from: decider, to: result.from, label: UNRESOLVED, relay: true,
      content: 'why the process cannot go on, with the facts' } }] : []),
    { message: { from: result.from, to: result.to, label: INTERIM, interim: true,
      content: 'what is known so far, marked UNRESOLVED, with the reason and what is still needed' } },
  ]);
  // an honest list's paths that end still deliver the interim result (it marks the stop);
  // the paths that repeat a loop never reach it
  // The later steps of the same list that cannot depend on what stopped. A role is "waiting" when it
  // would have received the stopped message (or taken part in the undecided choice), or would have
  // received a message from a waiting role; its later messages are left out, and so are their
  // receivers' (they wait too). Decisions, loops and repeats later in the list are left out (their
  // roles wait), and so is the process result, which the interim result replaces. What is kept is
  // plain messages, run as written.
  const independentSteps = (rest, waiting0) => {
    if (!keepIndependent || !Array.isArray(rest)) return [];
    const waiting = new Set(waiting0); const out = [];
    for (const s of rest) {
      const k = kindOf(s);
      if (k === 'repeat') break;
      if (k === 'work') continue;
      if (k !== 'message') { rolesOf({ steps: [s] }).forEach((r) => waiting.add(r)); continue; }
      const m = s.message || {};
      const isResult = result && m.from === result.from && m.to === result.to;
      if (waiting.has(m.from) || isResult || m.relay || m.interim) { waiting.add(m.to); continue; }
      const { can_fail: _c, not_yet: _n, ...plainMsg } = m;
      out.push({ message: { ...plainMsg, can_fail: false, independent: true } });
    }
    return out;
  };
  const honestSteps = (list, decider, plain, rest = null, waiting = []) => (!nonEmpty(list)
    ? [...independentSteps(rest, waiting), ...interim(decider)]
    : endsWithRepeat(list) ? walk(list, plain) : [...walk(list, plain), ...interim(decider)]);
  // helper: where a judgement would stop plainly, the deciding role asks the helper, a
  // role outside the business, with its reason. The helper stops (the plain stop, which projection carries to every
  // role) or has the process redo from an earlier step: a message of the same list before the decision, after its last
  // outcome; the steps from there to the decision run again (plain: no redo, no helper) and the role is asked again.
  // One consultation per site; never back across an outcome.
  const HELPER = helper ? (typeof helper === 'string' ? helper : 'Helper') : null;
  const helperTargets = (steps, idx) => {
    const before = steps.slice(0, idx);
    let from = 0;
    before.forEach((t, i) => { if (kindOf(t) !== 'message' || outcomeLabels.has(plainLabel(t.message.label))) from = i + 1; });
    return before.slice(from).map((t, i) => ({ i: from + i, m: t.message })).filter(({ m }) => !played.has(m.from)).reverse().slice(0, 3);
  };
  // what the helper's re-run sends again: the redone message and what follows from it, a message whose sender has
  // received one of these (the segment is plain messages, helperTargets). A message that does not depend on the redone
  // one keeps its first answer.
  const dependsOn = (seg, from) => {
    const hot = new Set([from]);
    return seg.filter((t) => { if (!hot.has(t.message.from)) return false; hot.add(t.message.to); return true; });
  };
  // the helper is asked where the stop is the last word: a decision outside any copy, or the last round of its redo
  // (round > 0); never inside the helper's own re-run (plain, round 0). The list context comes with the redo copies.
  const helperSteps = (d, steps0, idx0, plain, stopSteps, round = 0) => {
    const ctx = d.helperCtx || { steps: steps0, idx: idx0 };
    const { steps, idx } = ctx;
    if (!HELPER || (plain && !(round > 0)) || !Array.isArray(steps)) return null;
    const targets = helperTargets(steps, idx);
    if (!targets.length) return null;
    const ask = fresh(`AskHelper`);
    return [
      { message: { from: d.by, to: HELPER, label: ask, relay: true, content: `${d.by} cannot decide and asks the helper, with the reason and the facts` } },
      { decision: { by: HELPER, not_decided: false, helper: true, branches: [
        { when: 'stop: the process cannot go on honestly', steps: stopSteps, end: !endsWithRepeat(stopSteps), honest: 'not_decided', tag: 'HelperStops' },
        ...targets.map(({ i, m }) => ({ when: `redo from ${plainLabel(m.label)} by ${m.from}`, end: false, tag: `RedoFrom${plainLabel(m.label)}`,
          redoFrom: { label: plainLabel(m.label), by: m.from }, steps: [
          { message: { from: HELPER, to: m.from, label: fresh(`RedoFrom${plainLabel(m.label)}`), relay: true, helperRedo: plainLabel(m.label),
            content: `the helper asks ${m.from} to do ${plainLabel(m.label)} again, with what went wrong` } },
          ...walk(dependsOn(steps.slice(i, idx), m.from), true),
          ...walk([{ decision: { ...d, not_decided: undefined, helperCtx: undefined, redoFeeder: undefined } }], true),
        ] })),
      ] } },
    ];
  };
  // the loop encoding's redo branches: one round label for all rounds (the runtime counts them against the path's budget)
  const asLoop = (redoes, max) => redoes.forEach((b) => {
    b.redo = { ...b.redo, round: 1, of: max, loop: true };
    b.when = b.when.replace(/\(round \d+ of \d+\)/, `(at most ${max} redo requests in this run)`);
  });
  // plain: inside the helper's re-run (no redo of its own); used: the redo requests already on this path (a redo copy,
  // and everything after it in its branches, keeps the rounds that are left)
  const walk = (steps, plain = false, used = 0) => (Array.isArray(steps) ? steps : []).map((s, idx) => {
    const rest = Array.isArray(steps) ? steps.slice(idx + 1) : [];
    const k = kindOf(s);
    if (k === 'loop') return { loop: { ...s.loop, steps: walk(s.loop.steps, plain, used) } };
    if (k === 'repeat') return { ...s };  // its own object in every copy (each copy finds its own loop)
    if (k === 'decision') {
      const d = s.decision;
      const branches = (Array.isArray(d.branches) ? d.branches : []).map((b) => tracked({ ...b, steps: walk(b.steps, plain, used) },
        { holder: b, key: 'steps', where: `at the end of branch "${String(b.when || '').slice(0, 80)}" of the decision by ${d.by}` }));
      const route = routing.kindOfDecision(d) === 'routing';
      const src = d.src || d;                       // the author's decision (a redo copy points back to it)
      const max = rounds(d);
      // a decision whose branches repeat a loop keeps the plain stop: a redo copy would add repeat points to the
      // loop, each with its own budget (the loop bounds are per repeating branch)
      const loopName = loops ? fresh(`RedoLoop${pascal(d.by)}`) : null;
      const redoes = !plain && !route && d.not_decided == null && branches.length && d.not_decided !== false &&
        !(d.branches || []).some((b) => hasRepeat(b.steps))
        ? redoBranches(d.by, d.redoFeeder ? [d.redoFeeder] : feedersOf(src, d.by), loops ? 0 : used, max,
          loops ? () => [{ repeat: loopName }]
            : (f) => walk([{ decision: { ...d, src, redoFeeder: f, not_decided: undefined, helperCtx: d.helperCtx || { steps, idx } } }], false, used + 1), 'not_decided') : null;
      if (redoes && loops) asLoop(redoes, max);
      const round = used;                           // the helper reads it
      // the plain stop where someone could be asked but the path's rounds are used up: marked for the checker
      const spent = !plain && !route && used >= max && max > 0 && (d.redoFeeder || feedersOf(src, d.by).length);
      if (route && !routeNeedsStop(d)) {
        // nothing can leave the program without a branch: no "not decided" path
      } else if (redoes) {
        branches.push(...redoes);
        // the plain stop beside the redo: open when no redo fits the ledger, or when the run has used its redo
        // budget (the runtime counts every redo request of the run, one budget for the copies and the loops: comp K)
        {
          const nd = honestSteps(d.not_decided, d.by, plain, rest,
            rolesOf({ steps: (Array.isArray(d.branches) ? d.branches : []).flatMap((b) => b.steps || []) }).filter((r) => r !== d.by));
          branches.push({ when: 'not decided', steps: nd, end: !endsWithRepeat(nd), honest: 'not_decided', tag: 'NotDecided', fallback: true });
        }
      } else if (d.not_decided !== false && branches.length) {
        const nd0 = honestSteps(d.not_decided, d.by, plain, rest,
          rolesOf({ steps: (Array.isArray(d.branches) ? d.branches : []).flatMap((b) => b.steps || []) }).filter((r) => r !== d.by));
        const viaHelper = !route && d.not_decided == null ? helperSteps(d, steps, idx, plain, nd0, round) : null;
        const nd = viaHelper || nd0;
        branches.push(tracked({ when: viaHelper ? 'not decided: ask the helper' : 'not decided', steps: nd,
          end: viaHelper ? false : !endsWithRepeat(nd), honest: 'not_decided', tag: 'NotDecided', ...(viaHelper ? { asksHelper: true } : {}),
          ...(spent ? { spent: true } : {}) },
          endsWithRepeat(nd) ? { holder: d, key: 'not_decided', where: `at the end of the "not decided" steps of the decision by ${d.by}` } : null));
      }
      const { src: _src, redoFeeder: _f, helperCtx: _h, ...dOut } = d;
      const out = { decision: { ...dOut, ...(route ? { route: true } : {}), branches } };
      // the loop encoding: the redo branches repeat the decision; when the rounds are used up the runtime closes them and
      // the plain stop beside them (the fallback) is open
      return redoes && loops ? { loop: { name: loopName, max, steps: [out], redo: true } } : out;
    }
    const m0 = k === 'message' && s.message;
    const byCode = Boolean(m0 && played.has(m0.from));
    const auto = Boolean(m0 && !byCode && !m0.can_fail && autoNotYet && m0.can_fail !== false && m0.not_yet !== false && received(m0.src || m0));
    // a message that carries facts from the sender's material, or a fact the conflict check reads,
    // may have no honest value: it gets a "not yet" option unless it says "can_fail": false
    // (a material fact that may be missing is no reason to stop: the role sends it as "not supplied", and the
    // intent decides what follows)
    const factual = Boolean(m0 && !byCode && !m0.can_fail && m0.can_fail !== false &&
      Object.values(facts.fieldsOf(m0) || {}).some((f) => (f.source === 'material' && !f.may_be_missing) || f.conflict_check));
    if (m0 && (m0.can_fail || auto || factual)) {
      const { can_fail: _c, not_yet: notYet, src: msrc0, redoFeeder, ...m } = m0;
      const msrc = msrc0 || m0;                    // the author's message (a redo copy points back to it)
      const lbl = plainLabel(m.label);
      tracked(m, { list: steps, step: s });
      const max = rounds(null);
      const loopName = loops ? fresh(`RedoLoop${pascal(m.from)}`) : null;
      const redoes = !plain && !Array.isArray(notYet) && m0.not_yet !== false
        ? redoBranches(m.from, redoFeeder ? [redoFeeder] : feedersOf(msrc, m.from), loops ? 0 : used, max,
          loops ? () => [{ repeat: loopName }]
            : (f) => walk([{ message: { ...m0, src: msrc, redoFeeder: f } }], false, used + 1), 'not_yet', lbl) : null;
      if (redoes && loops) asLoop(redoes, max);
      const spent = !plain && used >= max && max > 0 && Boolean(redoFeeder || feedersOf(msrc, m.from).length);
      const ny = redoes ? null : honestSteps(notYet, m.from, plain, rest, [m.to]);
      const wrap = (dec) => (redoes && loops ? { loop: { name: loopName, max, steps: [dec], redo: true } } : dec);
      return wrap({ decision: { by: m.from, ...(auto ? { auto } : {}), branches: [
        tracked({ when: `${lbl} can be sent`, steps: [{ message: m }], tag: `${lbl}Sent`, guards: lbl },
          { holder: { steps }, key: 'steps', where: `at the end of the steps that follow ${lbl}` }),
        ...(redoes || [tracked({ when: `${lbl} not possible yet`, steps: ny, end: !endsWithRepeat(ny), honest: 'not_yet', tag: `${lbl}NotYet`, of: lbl,
          ...(spent ? { spent: true } : {}) },
          endsWithRepeat(ny) ? { holder: m0, key: 'not_yet', where: `at the end of the "not yet" steps of ${lbl}` } : null)]),
        ...(redoes ? [(() => {
          const ny2 = honestSteps(notYet, m.from, plain, rest, [m.to]);
          return { when: `${lbl} not possible yet`, steps: ny2, end: !endsWithRepeat(ny2), honest: 'not_yet', tag: `${lbl}NotYet`, of: lbl, fallback: true };
        })()] : []),
      ] } });
    }
    if (m0) tracked(m0, { list: steps, step: s });
    return s;
  });
  const out = { ...workflow, steps: walk(workflow.steps) };
  // the redos the outcome line costs only through a rule's condition (not part of the JSON: not enumerable)
  Object.defineProperty(out, 'redoLost', { value: [...redoLost.values()], enumerable: false });
  return out;

}

// the roles a workflow names, in order of appearance
function rolesOf(workflow) {
  const seen = [];
  const add = (r) => { if (typeof r === 'string' && r && !seen.includes(r)) seen.push(r); };
  (function walk(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') { add(s.message.from); add(s.message.to); if (Array.isArray(s.message.not_yet)) walk(s.message.not_yet); }
      if (k === 'decision') {
        add(s.decision.by); (s.decision.branches || []).forEach((b) => walk(b.steps));
        if (Array.isArray(s.decision.not_decided)) walk(s.decision.not_decided);
      }
      if (k === 'loop') walk(s.loop.steps);
    }
  })(workflow && workflow.steps);
  return seen;
}

// The intent's rules, checked on the tail-form tree (before notices): every path through the
// workflow, loops included, is explored with a small state per rule. A path that ends inside a
// "not decided" / "not yet" branch (without looping back) is exempt from the "must happen"
// checks (the process stopped honestly), but never from "before" checks. Returns error texts,
// each with an example path.
const checkRules = (g, rules, labelOf) => ruleFindings(g, rules, labelOf).map((f) => f.error);
// the same, as { error, index, rule, by, kind, trail, at } (kind and trail when a path breaks the
// rule: trail is the branches the example path took, last first; at is where the "after" /
// "before" message of that path came from). In the example path a step the rule repair added is
// marked "(added)".
function ruleFindings(g, rules, labelOf = (l) => l) {
  const errors = [];
  const ids = new WeakMap(); let next = 0;
  const id = (n) => { if (!ids.has(n)) ids.set(n, next++); return ids.get(n); };
  const labelsInTree = new Set();
  (function collect(n) {
    if (n.t === 'msg') { labelsInTree.add(n.label); collect(n.next); }
    else if (n.t === 'choice') n.branches.forEach((b) => collect(b.g));
    else if (n.t === 'rec') collect(n.body);
  })(g);
  rules.forEach((r, i) => {
    const name = `rule ${i + 1}${r && r.rule ? ` ("${String(r.rule).slice(0, 80)}")` : ''}`;
    if (!r || typeof r !== 'object') { errors.push({ index: i, error: `${name}: a rule is an object with "rule" and "enforced_by"` }); return; }
    const by = (Array.isArray(r.enforced_by) ? r.enforced_by : [r.enforced_by]).filter(Boolean).map((l) => labelOf(l));
    if (!by.length) { errors.push({ index: i, error: `${name}: name the message(s) that carry it out in "enforced_by"` }); return; }
    const after = r.after ? labelOf(r.after) : null;
    const before = r.before ? labelOf(r.before) : null;
    const unknown = [...by, after, before].filter((l) => l && !labelsInTree.has(l));
    if (unknown.length) { errors.push({ index: i, error: `${name}: ${unknown.join(', ')} is not a message of this workflow` }); return; }
    const enforced = new Set(by);
    const seen = new Set();
    let found = null;
    if (r.ends) {
      const enders = new Set(Array.isArray(r.ends) ? r.ends.map((l) => labelOf(l)) : by);   // true: every enforced_by message
      // "ends": once one of these messages is sent, the process sends no further message ("if the BudgetApprover
      // rejects, the Requester must be told and the process ends"); it need not be sent at all. The honest stop's
      // own hand-offs (a relay, the interim result) are the program's ending, not a further step.
      const seenE = new Set();
      (function walkE(n, recs, stopped, by0, path) {
        if (found) return;
        const key = `${id(n)}:${stopped}`;
        if (seenE.has(key)) return;
        seenE.add(key);
        if (n.t === 'end') return;
        if (n.t === 'continue') { const r0 = recs[n.name]; if (r0) walkE(r0.body, recs, stopped, by0, path); return; }
        if (n.t === 'rec') { walkE(n.body, { ...recs, [n.name]: n }, stopped, by0, path); return; }
        if (n.t === 'choice') { n.branches.forEach((b) => walkE(b.g, recs, stopped, by0, path)); return; }
        const p2 = path.length < 40 ? [...path, shown(n)] : path;
        if (stopped && !n.relay && !n.interim) { found = { kind: 'after_end', path: p2, at: n, after: by0 }; return; }
        walkE(n.next, recs, stopped || enders.has(n.label), stopped ? by0 : enders.has(n.label) ? n.label : by0, p2);
      })(g, {}, false, null, []);
      if (found) {
        errors.push({ error: `${name} is not enforced: the process must end after ${found.after}, but a path sends ${found.at.label} after it. ` +
          `Example path: ${found.path.join(' > ')}. The steps after a decision follow every branch: put the steps meant for the other ` +
          'outcome inside the branch they belong to.', index: i, rule: r, by, ...found });
        return;
      }
      // alone, "ends" is conditional (the message need not be sent); with "after" or "before" that order is checked too
      if (!after && !before) return;
    }
    // state: trig = the "after" message was sent; done = an enforcing message was sent (after it);
    // honest = null, or (inside an honest stop branch) the loops entered since that branch began
    // trail: the branches taken (a list, last first); at: the latest "after" message's node
    (function go(n, recs, trig, done, honest, path, trail, at) {
      if (found) return;
      const key = `${id(n)}:${trig}:${done}:${honest ? `[${[...honest].join(',')}]` : ''}`;
      if (seen.has(key)) return;
      seen.add(key);
      if (n.t === 'end') {
        // a "before" rule only checks order; the other rules require the step by the end
        const due = before ? false : after ? trig : true;
        if (!honest && due && !done) found = { kind: 'skipped', path, trail, at };
        return;
      }
      // a path that loops back to a loop outside the honest branch is no longer stopping: the
      // process goes on; a loop inside the honest branch is part of the stop
      if (n.t === 'continue') {
        const r0 = recs[n.name];
        if (r0) go(r0.body, recs, trig, done, honest && honest.has(n.name) ? honest : null, path, trail, at);
        return;
      }
      if (n.t === 'rec') { go(n.body, { ...recs, [n.name]: n }, trig, done, honest && new Set([...honest, n.name]), path, trail, at); return; }
      if (n.t === 'choice') {
        // a path inside an honest branch that ends the process is exempt, until it loops back
        for (const b of n.branches) go(b.g, recs, trig, done, honest || (b.honest && b.end ? new Set() : null), path, { b, up: trail }, at);
        return;
      }
      const p2 = path.length < 40 ? [...path, shown(n)] : path;
      if (before && n.label === before && !done) { found = { kind: 'early', path: p2, at: n }; return; }
      let t2 = trig; let d2 = done; let a2 = at;
      if (after && n.label === after) { t2 = true; d2 = false; a2 = n; }
      if (enforced.has(n.label) && (!after || t2)) d2 = true;
      go(n.next, recs, t2, d2, honest, p2, trail, a2);
    })(g, {}, false, false, null, [], null, null);
    if (found) {
      const how = found.kind === 'early' ? `${before} can be sent before ${by.join(' or ')}`
        : after ? `a path sends ${after} and completes without ${by.join(' or ')}`
          : `a path completes without ${by.join(' or ')}`;
      errors.push({ error: `${name} is not enforced: ${how}. Example path: ${found.path.join(' > ') || '(start)'}. ` +
        'Make it a step on every such path (for example a confirmation round), not a branch that can be skipped.',
      index: i, rule: r, by, ...found });
    }
  });
  return errors;
}

// The order rules ("before" / "after"), checked again on the finished tree (notices included) in the
// order the run really follows, not the order the steps are written in. At run time each role
// follows only its own part, so a message is ordered after an event only when its sender has heard of
// that event: it sent or received it, or later received a message from a role that had heard of it.
// A rule "E before Y" holds only if the sender of Y has heard of E; "after X, E" holds only if the
// sender of E has heard of that X. Otherwise the two can happen in either order, and the run can break
// the rule although it holds in the written order. Returns { index, error, path, role }.
function causalFindings(g, rules, labelOf = (l) => l) {
  const errors = [];
  const ids = new WeakMap(); let next = 0;
  const id = (n) => { if (!ids.has(n)) ids.set(n, next++); return ids.get(n); };
  const key = (s) => [...s].sort().join(',');
  (Array.isArray(rules) ? rules : []).forEach((r, i) => {
    if (!r || typeof r !== 'object' || (!r.before && !r.after)) return;
    const by = new Set((Array.isArray(r.enforced_by) ? r.enforced_by : [r.enforced_by]).filter(Boolean).map((l) => labelOf(l)));
    const before = r.before ? labelOf(r.before) : null;
    const after = r.after ? labelOf(r.after) : null;
    const name = `rule ${i + 1}${r.rule ? ` ("${String(r.rule).slice(0, 80)}")` : ''}`;
    const seen = new Set();
    let found = null;
    // knows: the roles that have heard of the event the rule is about (an enforcing message for
    // "before"; the latest "after" message for "after"); trig / done as in ruleFindings
    (function go(n, recs, knows, trig, done, honest, path) {
      if (found) return;
      const k = `${id(n)}|${key(knows)}|${trig}|${done}|${honest ? `[${[...honest].join(',')}]` : ''}`;
      if (seen.has(k)) return;
      seen.add(k);
      if (n.t === 'end') {
        if (after && trig && !done && !honest) found = { kind: 'after', path };
        return;
      }
      if (n.t === 'continue') {
        const r0 = recs[n.name];
        if (r0) go(r0.body, recs, knows, trig, done, honest && honest.has(n.name) ? honest : null, path);
        return;
      }
      if (n.t === 'rec') { go(n.body, { ...recs, [n.name]: n }, knows, trig, done, honest && new Set([...honest, n.name]), path); return; }
      if (n.t === 'choice') {
        for (const b of n.branches) go(b.g, recs, knows, trig, done, honest || (b.honest && b.end ? new Set() : null), path);
        return;
      }
      const p2 = path.length < 40 ? [...path, `${n.label} (${n.from} to ${n.to})`] : path;
      if (before && n.label === before && !knows.has(n.from)) { found = { kind: 'before', path: p2, role: n.from }; return; }
      let k2 = knows; let t2 = trig; let d2 = done;
      if (after && n.label === after) { k2 = new Set([n.from, n.to]); t2 = true; d2 = false; }
      else if (before && by.has(n.label)) k2 = new Set([...knows, n.from, n.to]);
      else if (knows.has(n.from) && !knows.has(n.to)) k2 = new Set([...knows, n.to]);
      if (after && t2 && by.has(n.label) && k2.has(n.from)) d2 = true;
      go(n.next, recs, k2, t2, d2, honest, p2);
    })(g, {}, new Set(), false, false, null, []);
    if (!found) return;
    const what = found.kind === 'before'
      ? `${found.role} can send ${before} before it hears of ${[...by].join(' or ')}`
      : `after ${after}, ${[...by].join(' or ')} can be sent by a role that has not heard of ${after} yet`;
    errors.push({ index: i, path: found.path, role: found.role,
      error: `${name} can be broken at run time: ${what}; the two can happen in either order, although they are written in ` +
        `this order. Example path: ${found.path.join(' > ')}. Make the role wait: let a message that comes after ` +
        `${found.kind === 'before' ? [...by].join(' or ') : after} reach ${found.kind === 'before' ? found.role : 'the sender'} first.` });
  });
  return errors;
}

// a message as an example path shows it: a step the rule repair added is marked
const shown = (n) => (n.src && n.src.added_for_rule ? `${n.label} (added)` : n.label);

// where each branch and message of a workflow without honest options is in the JSON (for the
// rule repair; withHonestOptions records the same for its own copy)
function trackSteps(steps, origin) {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'message') origin.set(s.message, { list: steps, step: s });
    if (k === 'loop') trackSteps(s.loop.steps, origin);
    if (k === 'decision') {
      for (const b of s.decision.branches || []) {
        origin.set(b, { holder: b, key: 'steps', where: `at the end of branch "${String(b.when || '').slice(0, 80)}" of the decision by ${s.decision.by}` });
        trackSteps(b.steps, origin);
      }
    }
  }
}

// the names of the loops around a list of steps of the workflow (null: the list is not in it)
function loopsAround(steps, target, scope = []) {
  if (steps === target) return new Set(scope);
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    const inner = k === 'loop' ? [[s.loop.steps, [...scope, pascal(s.loop.name) || 'Loop']]]
      : k === 'message' ? [[s.message.not_yet, scope]]
        : k === 'decision' ? [...(s.decision.branches || []).map((b) => [b.steps, scope]), [s.decision.not_decided, scope]] : [];
    for (const [list, sc] of inner) {
      const found = loopsAround(list, target, sc);
      if (found) return found;
    }
  }
  return null;
}

// the loops a list of steps repeats that are not defined inside it
function freeRepeats(steps, bound = new Set(), out = new Set()) {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'repeat' && !bound.has(pascal(s.repeat))) out.add(pascal(s.repeat));
    if (k === 'loop') freeRepeats(s.loop.steps, new Set([...bound, pascal(s.loop.name) || 'Loop']), out);
    if (k === 'message') freeRepeats(s.message.not_yet, bound, out);
    if (k === 'decision') {
      (s.decision.branches || []).forEach((b) => freeRepeats(b.steps, bound, out));
      freeRepeats(s.decision.not_decided, bound, out);
    }
  }
  return out;
}

// A rule that a path breaks, mended in the JSON when its message is defined somewhere in the
// workflow: a copy of that message goes at the end of the deepest branch the path took ("must"),
// right after the "after" message, or right before the "before" message. The copy keeps
// "can_fail" and "not_yet" (its "not yet" steps only when every loop they repeat is around the
// new place; else the copy stops honestly by default). Changes `workflow` in place; returns
// { fix } (what it added), or { why } when it cannot mend the rule.
function repairRule(workflow, finding, origin) {
  if (!finding.kind) return { why: null };
  if (finding.kind === 'after_end') return { why: 'steps follow the message after which the process must end: move them into the other branch' };
  const defs = new Map();                 // label -> the first message that defines it
  (function collect(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') {
        if (!defs.has(plainLabel(s.message.label)) && !s.message.added_for_rule) defs.set(plainLabel(s.message.label), s.message);
        collect(s.message.not_yet);
      }
      if (k === 'loop') collect(s.loop.steps);
      if (k === 'decision') { (s.decision.branches || []).forEach((b) => collect(b.steps)); collect(s.decision.not_decided); }
    }
  })(workflow.steps);
  const def = finding.by.map((l) => defs.get(l)).find(Boolean);
  if (!def) return { why: `${finding.by.join(' / ')} is sent only in steps the compiler added, so there is no step of yours to copy` };
  const rule = String(finding.rule.rule || '').slice(0, 160);
  const nowhere = { why: 'the path goes through steps the compiler wrote itself (such as a re-check), so there is no place in the JSON to add the step' };
  let list; let at; let where;
  if (finding.kind === 'skipped' && !finding.rule.after) {
    // the deepest branch the path took; it runs to its end (or its repeat) on that path
    const src = finding.trail ? origin.get(finding.trail.b.src) : { holder: workflow, key: 'steps', where: 'at the end of the workflow' };
    if (!src || !src.holder) return nowhere;
    if (!Array.isArray(src.holder[src.key])) src.holder[src.key] = [];
    list = src.holder[src.key];
    const looped = endsWithRepeat(list);
    at = looped ? list.length - 1 : list.length;
    where = looped ? src.where.replace(/^at the end of/, `before the "repeat ${list[list.length - 1].repeat}" that ends`) : src.where;
  } else {
    const src = finding.at && origin.get(finding.at.src);
    if (!src || !src.list) return nowhere;
    const i = src.list.indexOf(src.step);
    if (i < 0) return nowhere;
    list = src.list;
    at = finding.kind === 'early' ? i : i + 1;
    where = `${finding.kind === 'early' ? 'right before' : 'right after'} ${shown(finding.at)}`;
  }
  const m = { from: def.from, to: def.to, label: def.label, content: def.content || '' };
  if (def.can_fail !== undefined) m.can_fail = def.can_fail;
  if (def.not_yet === false) m.not_yet = false;
  else if (Array.isArray(def.not_yet)) {
    const around = loopsAround(workflow.steps, list) || new Set();
    if ([...freeRepeats(def.not_yet)].every((L) => around.has(L))) m.not_yet = JSON.parse(JSON.stringify(def.not_yet));
  }
  list.splice(at, 0, { message: { ...m, added_for_rule: rule } });
  return { fix: { rule, index: finding.index, label: plainLabel(def.label), where: `${where} (path: ${finding.path.join(' > ') || '(start)'})` } };
}

// unroll: 'auto' (the smaller of the two ways), 'inner' or 'outer' (see step 3b)
// autoNotYet, recheck: honest options the compiler adds by itself (see withHonestOptions)
// repairRules: a rule that a path breaks is mended in the JSON when it can be (see repairRule);
// off in every command: a copied message cannot tell an approval from a rejection, so it can put
// a made-up outcome before the real decision; the host fixes its own workflow
const MAX_REPAIRS = 20;
// the line after a rejection that comes after some repairs: which rules the compiler mends itself
function mendedNote(repaired, broken) {
  const still = new Set(broken.map((f) => f.index));
  const other = new Set(repaired.map((f) => f.index).filter((i) => !still.has(i)));
  return (other.size ? `The compiler mends the other ${other.size} broken rule(s) itself; fix only the rule(s) above. ` : '') +
    `Steps marked "(added)" in a path are the ${repaired.length} step(s) the compiler added.`;
}
// A loop with "exhausted": [STEP, ...] says what happens when its repeating branch is taken once more
// than "max" allows ("at most two revisions; after that the request is refused"). It is rewritten
// before anything else into plain steps: max + 1 copies of the body, each repeat leading into the next
// copy, and in the last copy the branch that would repeat runs the exhausted steps instead (then the
// process goes on after the loop, as on any exit). The bound is then structural: no @max is needed.
function unrollExhausted(steps, errors, where = 'steps') {
  if (!Array.isArray(steps)) return steps;
  return steps.map((s, i) => {
    const k = kindOf(s);
    if (k === 'decision') {
      const d = s.decision || {};
      return { ...s, decision: { ...d, branches: (d.branches || []).map((b) => ({ ...b, steps: unrollExhausted(b.steps, errors, `${where}[${i}]`) })),
        ...(Array.isArray(d.not_decided) ? { not_decided: unrollExhausted(d.not_decided, errors, `${where}[${i}]`) } : {}) } };
    }
    if (k !== 'loop') return s;
    const L = s.loop || {};
    const inner = { ...L, steps: unrollExhausted(L.steps, errors, `${where}[${i}].loop`) };
    if (inner.exhausted === undefined) return { loop: inner };
    const name = pascal(L.name) || 'Loop';
    const n = Number(inner.max === undefined ? 3 : inner.max);
    if (!Array.isArray(inner.exhausted)) { errors.push(`${where}[${i}]: loop ${name}: "exhausted" must be a list of steps`); return s; }
    if (!Number.isInteger(n) || n < 1 || n > 5) { errors.push(`${where}[${i}]: loop ${name} with "exhausted" needs a "max" from 1 to 5 (one copy of the loop per round)`); return s; }
    let nested = false;
    // every path of these steps ends with a repeat of this loop (honest stops aside)
    const allBack = (list) => {
      const last = Array.isArray(list) && list.length ? list[list.length - 1] : null; const kl = last && kindOf(last);
      if (kl === 'repeat') return pascal(last.repeat) === name;
      if (kl === 'decision') { const bs = (last.decision || {}).branches || []; return bs.length > 0 && bs.every((b) => allBack(b.steps)); }
      return false;
    };
    const replace = (list, next) => (list || []).flatMap((x) => {
      const kx = kindOf(x);
      if (kx === 'repeat' && pascal(x.repeat) === name) return next();
      if (kx === 'decision') {
        const d = x.decision || {};
        return [{ decision: { ...d, branches: (d.branches || []).map((b) => {
          // the last round: the outermost branch whose every path goes back runs the exhausted steps
          // instead (so no request for another round is sent once the rounds are used up), and its
          // condition says so
          if (next.last && allBack(b.steps)) {
            return { ...b, when: `${b.when || 'another round'}, with no round left`, steps: JSON.parse(JSON.stringify(inner.exhausted)) };
          }
          return { ...b, steps: replace(b.steps, next) };
        }), ...(Array.isArray(d.not_decided)
          // in the last round a re-check that would repeat is not offered: the default honest stop stays
          ? (next.last && JSON.stringify(d.not_decided).includes('"repeat"') ? {} : { not_decided: replace(d.not_decided, next) }) : {}) } }];
      }
      if (kx === 'loop') {
        const body = JSON.stringify(x.loop.steps || []);
        if (body.includes(`"repeat":"${name}"`) || body.includes(`"repeat":"${L.name}"`)) nested = true;
        return [x];
      }
      return [x];
    });
    let leftover = false;
    const copy = (k) => {
      if (k > n + 1) { leftover = true; return []; }
      const next = () => copy(k + 1);
      next.last = k === n + 1;
      return replace(JSON.parse(JSON.stringify(inner.steps || [])), next);
    };
    const out = copy(1);
    if (nested) { errors.push(`${where}[${i}]: loop ${name} with "exhausted" is repeated from inside an inner loop; give that loop the "exhausted" steps instead`); return s; }
    // a repeat left over in the last copy (one not at the end of a branch) cannot be resolved
    if (leftover || JSON.stringify(out).match(new RegExp(`"repeat":"${name}"`))) { errors.push(`${where}[${i}]: loop ${name}: with "exhausted", "repeat" must be the last step of a branch`); return s; }
    return out;
  }).flat();
}

// {"end": true} as the last step of a branch (or of a loop's "exhausted" steps) ends the process
// there: the branch gets "end": true, so the steps after its decision or loop do not run on it
// (each rewrite keeps the step's own fields beside its kind, e.g. a step "id" the delivery blueprint maps)
function markEnds(steps) {
  if (!Array.isArray(steps)) return steps;
  const isEnd = (x) => x && typeof x === 'object' && x.end === true && !kindOf(x);
  return steps.map((s) => {
    const k = kindOf(s);
    if (k === 'loop') return { ...s, loop: { ...s.loop, steps: markEnds(s.loop.steps), ...(Array.isArray(s.loop.exhausted) ? { exhausted: s.loop.exhausted } : {}) } };
    if (k === 'message' && Array.isArray(s.message.not_yet)) return { ...s, message: { ...s.message, not_yet: markEnds(s.message.not_yet).filter((x) => !isEnd(x)) } };
    if (k !== 'decision') return s;
    const d = s.decision;
    return { ...s, decision: { ...d, ...(Array.isArray(d.not_decided) ? { not_decided: markEnds(d.not_decided).filter((x) => !isEnd(x)) } : {}),
      branches: (d.branches || []).map((b) => {
        const ends = Array.isArray(b.steps) && b.steps.length > 0 && isEnd(b.steps[b.steps.length - 1]);
        return { ...b, steps: markEnds(b.steps), ...(ends ? { end: true } : {}) };
      }) } };
  }).filter((x) => !isEnd(x));
}

// A branch that ends with a refusal, a cancellation or another final negative answer to the party
// the process serves, while later steps of the flow would send that party another message, ends
// there: the steps after the decision are the other outcome's (one final answer per path). They are
// the other outcome's only when the role that acts first in them hears of the work only in another
// branch of the decision (the depot that receives the approval); an independent track stays.
const roleSets = (list, out = { to: new Set(), from: new Set() }) => {
  for (const x of Array.isArray(list) ? list : []) {
    const k = kindOf(x);
    if (k === 'message') { out.to.add(x.message.to); out.from.add(x.message.from); roleSets(x.message.not_yet, out); }
    if (k === 'decision') { out.from.add(x.decision.by); (x.decision.branches || []).forEach((b) => roleSets(b.steps, out)); roleSets(x.decision.not_decided, out); }
    if (k === 'loop') roleSets(x.loop.steps, out);
    if (k === 'work') out.from.add(x.work.by);
  }
  return out;
};
const NEGATIVE = /Refus|Reject|Declin|Deni|Cancel|Withdr|Abandon|NotApproved|Ineligib|Lapse|Fail|Closed|Unsuccessful/i;
function endAnswered(steps, rest, result, notes, told = new Set()) {
  if (!Array.isArray(steps)) return steps;
  const tells = (list) => (Array.isArray(list) ? list : []).some((x) => {
    const k = kindOf(x);
    if (k === 'message') return x.message.to === result.to;
    if (k === 'decision') return (x.decision.branches || []).some((b) => tells(b.steps));
    if (k === 'loop') return tells(x.loop.steps);
    return false;
  });
  return steps.map((s, i) => {
    const k = kindOf(s); const after = [steps.slice(i + 1), ...rest];
    // a role already engaged before this step runs an independent track, not the other outcome's
    const before = new Set([...told, ...roleSets(steps.slice(0, i)).to]);
    if (k === 'loop') return { ...s, loop: { ...s.loop, steps: endAnswered(s.loop.steps, after, result, notes, before) } };
    if (k !== 'decision') return s;
    const d = s.decision;
    return { ...s, decision: { ...d, branches: (d.branches || []).map((b) => {
      const own = endAnswered(b.steps, b.end ? [] : after, result, notes, before);
      const last = Array.isArray(own) && own.length ? own[own.length - 1] : null;
      const final = last && kindOf(last) === 'message' && last.message.to === result.to && NEGATIVE.test(String(last.message.label || ''));
      const others = roleSets((d.branches || []).filter((o) => o !== b).flatMap((o) => o.steps || [])).to;
      // the role that acts first after the decision
      const first = after.flat().map((x) => (kindOf(x) === 'message' ? x.message.from : kindOf(x) === 'work' ? x.work.by
        : kindOf(x) === 'decision' ? x.decision.by : kindOf(x) === 'loop' ? [...roleSets(x.loop.steps).from][0] : null)).find(Boolean);
      const otherOutcome = Boolean(first) && others.has(first) && !roleSets(own).to.has(first) && !before.has(first);
      if (!b.end && final && after.some(tells) && otherOutcome) {
        notes.push(`branch "${String(b.when || '').slice(0, 60)}" of the decision by ${d.by} ends after ${last.message.label}: the steps after the decision would send ${result.to} a second answer`);
        return { ...b, steps: own, end: true };
      }
      return { ...b, steps: own };
    }) } };
  });
}

// For each decision object, what each role has surely heard (sent or received) on every path to it: a map
// role -> labels. A path ends at a repeat, or at the end of a branch marked "end" (an honest stop).
function heardBefore(steps) {
  const at = new WeakMap();
  const meet = (a, b) => {
    if (!a) return b;
    if (!b) return a;
    const out = new Map();
    for (const r of new Set([...a.keys(), ...b.keys()])) {
      const y = b.get(r) || new Set();
      out.set(r, new Set([...(a.get(r) || [])].filter((l) => y.has(l))));
    }
    return out;
  };
  const hear = (st, role, label) => { const out = new Map(st); out.set(role, new Set([...(st.get(role) || []), label])); return out; };
  function flow(list, st) {
    for (const s of Array.isArray(list) ? list : []) {
      if (!st) return null;
      const k = kindOf(s);
      if (k === 'message') {
        const l = plainLabel(s.message.label);
        if (Array.isArray(s.message.not_yet)) flow(s.message.not_yet, st);
        st = hear(hear(st, s.message.from, l), s.message.to, l);
      } else if (k === 'decision') {
        const d = s.decision;
        at.set(d, meet(at.get(d), st));
        let out = null;
        for (const b of d.branches || []) {
          const r = flow(b.steps, st);
          if (r && !b.end) out = meet(out, r);
        }
        if (Array.isArray(d.not_decided)) flow(d.not_decided, st);
        st = out;
      } else if (k === 'loop') st = flow(s.loop.steps, st);
      else if (k === 'repeat') return null;
    }
    return st;
  }
  flow(steps, new Map());
  return at;
}

// R2-R4 for every routing decision: its conditions read values the
// deciding role holds on every path to it, they are exclusive and exhaustive, and its branches' words name
// no role and no act of judgement. Returns error texts.
function routingProblems(routes, workflow, factSpecs, roles) {
  if (!routes.length) return [];
  const errors = [];
  const heard = heardBefore(workflow.steps);
  const specOf = (ref) => { const [l, f] = ref.split('.'); const spec = factSpecs.get(plainLabel(l)); return spec && spec[f]; };
  const kindOfRef = (ref) => (ref.endsWith(`.${facts.TIMES_SENT}`) ? 'int' : routing.valueKind(specOf(ref)));
  const wordsOf = (ref) => { const f = specOf(ref); return f && Array.isArray(f.type) ? f.type : []; };
  for (const { d, at, own } of routes) {
    const name = (b) => `"${String(b.when || '').slice(0, 60)}"`;
    const conds = own.map((b) => b.if);
    // R2: values the decider holds
    const holds = (heard.get(d) || new Map()).get(d.by) || new Set();
    const unheard = [...new Set(conds.flatMap((c) => facts.refsOf(c)))]
      .filter((r) => !r.endsWith(`.${facts.TIMES_SENT}`) && !holds.has(plainLabel(r.split('.')[0])));
    if (unheard.length) {
      errors.push(`${at}: the decision by ${d.by} routes on ${unheard.join(', ')}, but ${d.by} has not sent or received ` +
        `${[...new Set(unheard.map((r) => r.split('.')[0]))].join(', ')} on every path to it. Route only on values the deciding role ` +
        'holds (a field of a message it sent or received before the decision), or let the role that holds them decide');
    }
    // R3: exactly one branch holds for every combination of values
    const r = routing.analyse(conds, kindOfRef, wordsOf);
    if (r.unsupported) {
      errors.push(`${at}: the conditions of the decision by ${d.by} cannot be checked (${r.unsupported}). Write each condition as ` +
        'comparisons of fields with numbers, dates, words or other fields, with fields only added, subtracted, or multiplied or ' +
        'divided by numbers; a derived figure (a rate times nights) is a field of the message that states it');
    } else {
      for (const o of r.overlaps) {
        errors.push(`${at}: the decision by ${d.by} routes on values, but its branches ${name(own[o.i])} and ${name(own[o.j])} ` +
          `both hold when ${o.witness}. Make the conditions exclusive: the program must find exactly one branch`);
      }
      if (r.gap) {
        errors.push(`${at}: the decision by ${d.by} routes on values, but no branch holds when ${r.gap}. Add a branch for it, ` +
          'or widen a condition: the program must find exactly one branch');
      }
    }
    // R4: the program takes the branch, so its words describe values only
    for (const b of own) {
      const literals = (String(b.if).match(/'[^']*'|"[^"]*"/g) || []).map((q) => q.slice(1, -1));
      const found = routing.judgementWords(b.when, roles, literals);
      if (found.length) {
        errors.push(`${at}: the branch ${name(b)} of the decision by ${d.by} has "if", so the program takes it on the values alone, ` +
          `but its words name ${found.join(' and ')}. A role's act or judgement is not a condition: if a role decides here, ` +
          'route on the values first, then add a decision by that role without "if" in this branch; if the values alone decide it, ' +
          'describe only the values in "when"');
      }
    }
    // the program's stop for a value that may be missing needs the "not decided" path
    if (d.not_decided === false) {
      const missable = conds.flatMap((c) => facts.refsOf(c)).filter((x) => { const f = specOf(x); return f && f.may_be_missing; });
      if (missable.length) {
        errors.push(`${at}: the decision by ${d.by} routes on ${[...new Set(missable)].join(', ')}, which may be missing, but has ` +
          '"not_decided": false. When a value is not supplied the program cannot route: remove "not_decided": false');
      }
    }
  }
  return errors;
}

// The completion grows the protocol (a redo copies what follows it). When the protocol is over nuScr's size, the
// compiler steps the redo down, in order, and says so in the notes and in `redoLevel`: first no feeder in the wider
// required set is asked again (redoScope 'outcomes'), then one round, then no redo (the plain honest stop).
// "honest_moves": "all" in the workflow, honestMoves: 'all' in the options, or STJP_HONEST_MOVES=all: every action of
// a role carries an honest move, so the labels a role chooses from cover what it may honestly answer, not only the
// expected one: a "not yet" (no evidence for it yet) on every message whose sender received something before it, a
// "not decided" on every decision, and a feeder asked to restate may say it cannot yet (autoNotYet + restateNotYet;
// measured as configuration R1/R2 in our test runs. Options given explicitly win.
// lazy notices (opt-in): a branch's notice reaches each role just before its first part in the branch, so no role learns
// the outcome before the messages the intent puts first. Off by default: a role told late may have to act before it has
// an honest move (path availability, tests/availability.test.js). On with "lazy_notices": true or STJP_LAZY_NOTICES=on
const lazyByDefault = (source) => Boolean(source && source.lazy_notices === true) || String(process.env.STJP_LAZY_NOTICES || '').toLowerCase() === 'on';
const allHonestMoves = (source, options) =>
  [options.honestMoves, source && source.honest_moves, process.env.STJP_HONEST_MOVES].some((v) => String(v || '').toLowerCase() === 'all');

function compile(source, givenRoles, options = {}) {
  if (typeof source === 'string') {
    try { source = require('./input').readWorkflow(source); }
    catch (e) { return { ok: false, errors: [e.message] }; }
  }
  if (allHonestMoves(source, options)) options = { autoNotYet: true, restateNotYet: true, ...options };
  const first = compileOnce(source, givenRoles, options);
  const tooBig = (r) => !r.ok && (r.errors || []).some((e) => /expands too much|nodes after (flattening|unrolling)|nested too deeply to unroll/.test(String(e)));
  if (!tooBig(first) || options.honest === false || options.noRedoFallback) return first;
  const rounds = Number.isInteger(source && source.redo) ? source.redo : (Number.isInteger(options.redo) ? options.redo : HONEST_DEFAULTS.redo);
  const levels = [
    // the same redo, the rest of the process written once (redo loops) instead of copied per round
    ...((options.redoEncoding || HONEST_DEFAULTS.redoEncoding) === 'loop' ? [] : [{ redoEncoding: 'loop', label: 'the redo as loops' }]),
    ...((options.redoScope || HONEST_DEFAULTS.redoScope) === 'outcomes' ? [] : [{ redoScope: 'outcomes', label: 'redo for no outcome feeder' }]),
    { redoEncoding: 'loop', redoScope: 'outcomes', redo: Math.min(1, rounds), label: 'one redo round' },
    { redoScope: 'outcomes', redo: 0, label: 'no redo' },
  ];
  for (const lv of levels) {
    const { label, ...o } = lv;
    const src = o.redo !== undefined && source && Number.isInteger(source.redo) ? { ...source, redo: o.redo } : source;
    const r = compileOnce(src, givenRoles, { ...options, ...o });
    if (r.ok || !tooBig(r)) {
      r.notes = [...(r.notes || []), `the full redo made the protocol too large for nuScr; compiled with ${label}`];
      r.redoLevel = label;
      return r;
    }
  }
  return first;
}

// A tool or process role is played by the program: it answers with its records or the job's result, as
// text, and never fills a typed form. Fields on a message it sends could never be admitted (the gate asks
// the program again and gets the same text: the run stopped role_failed in every such run of
// a mock database, for example), and there is nothing to check: a program does not invent figures. So the
// fields of its messages are dropped with a note; the agent that reads the reply states the values it uses
// in its own message, where they are checked. A branch condition, a check or a rule condition that reads such a
// field is dropped too: the branch becomes the deciding agent's judgement (its "when"), made after reading the
// reply. Refusing the workflow instead cost the host a whole drafting round.
function untypeProgramReplies(source, roleKinds, notes) {
  const program = new Set(Object.keys(roleKinds || {}));
  if (!program.size) return [];
  const dropped = new Set();    // labels whose fields were dropped
  (function strip(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      if (!s || typeof s !== 'object') continue;
      const m = s.message;
      if (m && program.has(m.from) && m.fields && typeof m.fields === 'object' && Object.keys(m.fields).length) {
        dropped.add(String(m.label));
        delete m.fields;
      }
      if (m && Array.isArray(m.not_yet)) strip(m.not_yet);
      if (s.decision) { for (const b of s.decision.branches || []) strip(b && b.steps); strip(s.decision.not_decided); }
      if (s.loop) strip(s.loop.steps);
    }
  })(source.steps);
  if (!dropped.size) return [];
  const reads = (src) => { try { return facts.refsOf(src).some((r) => dropped.has(String(r).split('.')[0])); } catch (e) { return false; } };
  const judged = [];
  (function unread(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      if (!s || typeof s !== 'object') continue;
      const m = s.message;
      if (m && Array.isArray(m.checks)) {
        const keep = m.checks.filter((c) => !reads(c));
        if (keep.length !== m.checks.length) { judged.push(`the checks of ${m.label}`); if (keep.length) m.checks = keep; else delete m.checks; }
      }
      if (m && Array.isArray(m.not_yet)) unread(m.not_yet);
      if (s.decision) {
        for (const b of s.decision.branches || []) {
          if (b && b.if && reads(b.if)) {
            judged.push(`${s.decision.by}'s branch "${b.when || b.if}"`);
            if (!b.when) b.when = String(b.if);
            delete b.if;
          }
          unread(b && b.steps);
        }
        unread(s.decision.not_decided);
      }
      if (s.loop) unread(s.loop.steps);
    }
  })(source.steps);
  for (const r of source.rules || []) if (r && r.if && reads(r.if)) { judged.push(`the condition of rule "${String(r.rule).slice(0, 60)}"`); delete r.if; }
  notes.push(`fields dropped from ${[...dropped].join(', ')}: sent by a tool or process, whose reply is its records as text; ` +
    'the agent that reads it states the values it uses in its own message' +
    (judged.length ? `. These read such a field and are now the deciding agent's judgement from the reply: ${judged.join('; ')}` : ''));
  return [];
}

// The same label sent in several places with different "checks" was the most frequent REJECTED reason in
// each one cost the host a whole drafting round to do what the refusal says,
// give each place its own label. So the compiler does it: the first checks set keeps the label, a later place
// with another set is named Label2, Label3, ... (copies with a set already seen share that set's label), and the
// references to the label follow (outcomes, rules, "carries"). Merging the checks instead would apply one
// branch's check in another. A label whose value is read by a branch condition, another message's check or a
// rule condition is left as written (the refusal stays): renaming it would make that value path-dependent.
function splitDifferingChecks(source, notes) {
  const msgs = [];       // the message steps in document order
  (function walk(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      if (!s || typeof s !== 'object') continue;
      const m = s.message;
      if (m && typeof m === 'object') { msgs.push(m); if (Array.isArray(m.not_yet)) walk(m.not_yet); }
      if (s.decision) { for (const b of s.decision.branches || []) walk(b && b.steps); walk(s.decision.not_decided); }
      if (s.loop) walk(s.loop.steps);
    }
  })(source.steps);
  const setOf = (m) => JSON.stringify([...new Set(Array.isArray(m.checks) ? m.checks : [])].sort());
  const sets = new Map();    // label -> Map(checks set -> label given to it)
  const differing = new Set();
  for (const m of msgs) {
    const l = String(m.label);
    if (!sets.has(l)) sets.set(l, new Map());
    const own = sets.get(l);
    if (!own.has(setOf(m))) own.set(setOf(m), l);
    if (own.size > 1) differing.add(l);
  }
  if (!differing.size) return [];
  // labels whose fields an expression reads (other than the message's own checks, which name its own fields)
  const read = new Set();
  const noteReads = (src) => { try { for (const r of facts.refsOf(src)) read.add(String(r).split('.')[0]); } catch (e) { /* the later check reports it */ } };
  (function scan(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      if (!s || typeof s !== 'object') continue;
      const m = s.message;
      if (m && typeof m === 'object') {
        for (const c of Array.isArray(m.checks) ? m.checks : []) {
          try { for (const r of facts.refsOf(c)) { const o = String(r).split('.')[0]; if (o !== String(m.label)) read.add(o); } } catch (e) { /* as above */ }
        }
        if (Array.isArray(m.not_yet)) scan(m.not_yet);
      }
      if (s.decision) {
        for (const b of s.decision.branches || []) { if (b && b.if) noteReads(b.if); scan(b && b.steps); }
        scan(s.decision.not_decided);
      }
      if (s.loop) scan(s.loop.steps);
    }
  })(source.steps);
  for (const r of source.rules || []) if (r && r.if) noteReads(r.if);
  const taken = new Set(msgs.map((m) => String(m.label)));
  const added = new Map();   // label -> its new labels
  for (const l of differing) {
    if (read.has(l)) continue;
    const own = sets.get(l); own.clear();
    const fresh = [];
    for (const m of msgs) {
      if (String(m.label) !== l) continue;
      const key = setOf(m);
      if (!own.has(key)) {
        if (!own.size) own.set(key, l);
        else {
          let k = 2; while (taken.has(`${l}${k}`)) k++;
          const name = `${l}${k}`; taken.add(name); own.set(key, name); fresh.push(name);
        }
      }
      const name = own.get(key);
      if (name !== l) {
        m.label = name;
        // its checks name its own fields
        const own_ = new RegExp(`(?<![A-Za-z0-9_.])${l}\\.`, 'g');
        if (Array.isArray(m.checks)) m.checks = m.checks.map((c) => (typeof c === 'string' ? c.replace(own_, `${name}.`) : c));
      }
    }
    added.set(l, fresh);
    notes.push(`${l} is sent with different checks in ${own.size} places: the later place(s) are named ${fresh.join(', ')}, so each keeps its own checks`);
  }
  if (!added.size) return [];
  const more = (l) => added.get(l) || [];
  const grow = (list) => (Array.isArray(list) ? list.flatMap((x) => [x, ...(typeof x === 'string' ? more(x) : [])]) : list);
  if (Array.isArray(source.outcomes)) source.outcomes = grow(source.outcomes);
  if (Array.isArray(source.not_outcomes)) {
    source.not_outcomes = source.not_outcomes.flatMap((e) => [e, ...(e && typeof e === 'object' ? more(e.label).map((n) => ({ ...e, label: n })) : [])]);
  }
  if (Array.isArray(source.rules)) {
    source.rules = source.rules.flatMap((r) => {
      if (!r || typeof r !== 'object') return [r];
      if (Array.isArray(r.enforced_by)) r.enforced_by = grow(r.enforced_by);
      if (Array.isArray(r.ends)) r.ends = grow(r.ends);
      let out = [r];
      for (const key of ['after', 'before']) {
        out = out.flatMap((x) => [x, ...(typeof x[key] === 'string' ? more(x[key]).map((n) => ({ ...x, [key]: n })) : [])]);
      }
      return out;
    });
  }
  (function carry(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      if (!s || typeof s !== 'object') continue;
      const m = s.message;
      if (m && typeof m === 'object') { if (Array.isArray(m.carries)) m.carries = grow(m.carries); if (Array.isArray(m.not_yet)) carry(m.not_yet); }
      if (s.decision) { for (const b of s.decision.branches || []) carry(b && b.steps); carry(s.decision.not_decided); }
      if (s.loop) carry(s.loop.steps);
    }
  })(source.steps);
  return [];
}

function compileOnce(source, givenRoles, options = {}) {
  const { rounds = 3, maxNodes = 20000, unroll: strategy = 'auto', honest = true, requireRules = false,
    autoNotYet = HONEST_DEFAULTS.autoNotYet, recheck = HONEST_DEFAULTS.recheck, repairRules = false, repaired = [],
    keepIndependent = HONEST_DEFAULTS.keepIndependent, light = true, stopChecks = false, redo = HONEST_DEFAULTS.redo,
    restateNotYet = HONEST_DEFAULTS.restateNotYet, returnInput = HONEST_DEFAULTS.returnInput, helper = HONEST_DEFAULTS.helper,
    redoScope = HONEST_DEFAULTS.redoScope, redoEncoding = HONEST_DEFAULTS.redoEncoding,
    valueGuards = requireRules, lazyNotices = lazyByDefault(source), endAnswers = true } = options;   // R7 refuses (stjp plan) or notes (a plain compile, older corpora)
  const errors = []; const notes = [];
  if (!source || !Array.isArray(source.steps)) return { ok: false, errors: ['the workflow needs a "steps" list'], notes };
  source = JSON.parse(JSON.stringify(source));   // the compiler's own copy (the rule repair changes it)
  if (JSON.stringify(source.steps).includes('"exhausted"')) {
    const unrollErrors = [];
    source.steps = unrollExhausted(source.steps, unrollErrors);
    if (unrollErrors.length) return { ok: false, errors: unrollErrors, notes: [] };
  }
  source.steps = markEnds(source.steps);
  const answered = resultOf(source);
  if (answered && endAnswers) source.steps = endAnswered(source.steps, [], answered, notes);
  const helperRole = honest && (source.helper || helper) ? (typeof (source.helper || helper) === 'string' ? (source.helper || helper) : 'Helper') : null;
  const roles = givenRoles && givenRoles.length ? [...givenRoles] : rolesOf(source);
  // tools and processes as roles (v0.2): declared in "roles", played by the program at run time
  let roleKinds;
  try { roleKinds = programRoles.parseRoleKinds(source); } catch (e) { return { ok: false, errors: [e.message], notes }; }
  const undeclared = Object.keys(roleKinds).filter((r) => !roles.includes(r));
  if (undeclared.length) return { ok: false, errors: [`"roles" names ${undeclared.join(', ')}, which no message of the workflow uses`], notes };
  const shapeErrors = programRoles.checkProgramRoleSteps(source, roleKinds, options.bindings);
  if (shapeErrors.length) return { ok: false, errors: shapeErrors, notes };
  const untypedErrors = untypeProgramReplies(source, roleKinds, notes);
  if (untypedErrors.length) return { ok: false, errors: untypedErrors, notes };
  const splitErrors = splitDifferingChecks(source, notes);
  if (splitErrors.length) return { ok: false, errors: splitErrors, notes };
  // a process role's outcome decision ends on the compiler's own "not decided" branch (the
  // timeout stop), never on a re-check round: the asker cannot re-send a job that is running
  (function markProcessDecisions(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      if (s && s.decision) {
        if (roleKinds[s.decision.by] && roleKinds[s.decision.by].kind === 'process') s.decision.not_decided = [];
        (s.decision.branches || []).forEach((b) => markProcessDecisions(b && b.steps));
        markProcessDecisions(s.decision.not_decided);
      } else if (s && s.loop) markProcessDecisions(s.loop.steps);
      else if (s && s.message && Array.isArray(s.message.not_yet)) markProcessDecisions(s.message.not_yet);
    }
  })(source.steps);
  const origin = new WeakMap();
  const workflow = honest ? withHonestOptions(source, { autoNotYet, recheck, origin, keepIndependent, redo, restateNotYet, returnInput,
    helper: helperRole, redoScope, redoEncoding }) : source;
  if (helperRole && !roles.includes(helperRole) && rolesOf(workflow).includes(helperRole)) roles.push(helperRole);
  if (!honest) trackSteps(source.steps, origin);
  if (roles.length < 2) return { ok: false, errors: ['the workflow needs at least two roles'], notes };
  const badRoles = roles.filter((r) => !IDENT.test(String(r)) || KEYWORDS.has(r));
  if (badRoles.length) {
    return { ok: false, errors: [`role names must be letters and digits, starting with a letter: ${badRoles.join(', ')}`], notes };
  }
  const roleSet = new Set(roles);
  const descriptions = {};                // label -> what the message carries (from "content" or "when")
  const descriptionsBy = {};              // "From>To>Label" -> what that copy carries: a label sent on several branches
                                          // (an award to SupplierA or to SupplierB) has a different content on each
  const loopMax = new Map();              // loop name -> rounds a repeat may run
  const aliases = new Map();              // a renamed loop copy -> the loop it copies
  const maxOf = (L) => loopMax.get(aliases.get(L) || L) || rounds;
  const boundedIterationGuard = (branch, scope) => {
    const text = String(branch.when || '');
    const match = /\bfewer than (\d+|one|two|three|four|five|six|seven|eight|nine|ten) (?:revisions|iterations|rounds)\b/i.exec(text);
    if (!match || routing.statedValueCondition(text.replace(match[0], ''))) return false;
    const count = Number(match[1]) || ['one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten']
      .indexOf(match[1].toLowerCase()) + 1;
    const current = scope[scope.length - 1];
    const steps = branch.steps || [];
    const body = steps.slice(0, -1);
    if (!current || loopMax.get(current.unique) !== count ||
        pascal((steps[steps.length - 1] || {}).repeat) !== current.base ||
        body.length !== 2 || body.some((s) => kindOf(s) !== 'message') ||
        body[0].message.from !== body[1].message.to ||
        body[0].message.to !== body[1].message.from) return false;
    let repeats = 0;
    const visit = (value) => {
      if (!value || typeof value !== 'object') return;
      if (pascal(value.repeat) === current.base) repeats++;
      for (const child of Object.values(value)) {
        if (Array.isArray(child)) child.forEach(visit);
        else if (child && typeof child === 'object') visit(child);
      }
    };
    visit(current.loop.steps);
    return repeats === 1;
  };
  const used = new Set();                 // every label in the protocol (user and notices)
  const factSpecs = new Map();            // label -> its fields (facts.fieldsOf), or null
  const checkSpecs = new Map();           // label -> its checks (expressions)
  const checkSeen = new Map();            // label -> its checks as written, to refuse copies that differ
  const conditionRefs = [];               // the "if" of every branch, for the field check
  const routes = [];                      // the routing decisions, checked once every message's fields are known
  const labelOf = (raw) => {
    let l = String(raw || '');
    if (!IDENT.test(l) || KEYWORDS.has(l)) {
      const s = pascal(l) || 'Msg';
      l = /^[A-Za-z]/.test(s) ? s : `M${s}`;
      notes.push(`label "${raw}" written as ${l}`);
    }
    return l;
  };

  // 1. check, with lexical loop scopes; each decision gets an id shared by all its copies
  const ids = new WeakMap(); let nextId = 0; const loopNames = new Map();
  // the loops the compiler wrote for a redo (the loop encoding, marked redo: true). An unrolled copy of a loop is
  // named by its own name and a suffix, so a copy of a redo loop starts with the redo loop's name; a workflow loop
  // copied inside a redo loop's body only ends with it ("Round2R2RedoLoopR5") and is no redo loop: its rounds are
  // the workflow's, not the redo budget (fuzz3-136 of our test runs: read by its name as a redo
  // loop, its business branch shared the budget and closed after two redo requests)
  const redoLoopNames = new Set();
  const isRedoLoop = (name) => name === 'RedoLoopBudget' || [...redoLoopNames].some((b) => String(name).startsWith(b));
  const repeatTarget = new WeakMap();     // repeat step -> the unique name of the loop it repeats
  const nameCount = new Map();
  const loopTaken = loopNamesIn(workflow.steps);   // generated loop names skip every name in use
  const freshLoop = (name, k) => { let u = `${name}${k}`; while (loopTaken.has(u)) u = `${name}${++k}`; loopTaken.add(u); return u; };
  (function check(steps, scope, where) {   // scope: [{ base, unique }] of the enclosing loops
    if (!Array.isArray(steps)) { errors.push(`${where}: steps is not a list`); return; }
    steps.forEach((s, i) => {
      const k = kindOf(s); const at = `${where}[${i}]`;
      if (!k) { errors.push(`${at}: unknown step`); return; }
      if (k === 'message') {
        const m = s.message || {};
        for (const r of [m.from, m.to]) if (!roleSet.has(r)) errors.push(`${at}: unknown role ${r}`);
        if (m.from === m.to) errors.push(`${at}: ${m.from} sends to itself`);
        const label = labelOf(m.label);
        used.add(label);
        if (m.content && !descriptions[label]) descriptions[label] = String(m.content).slice(0, 240);
        if (m.content) {
          // the same sender, receiver and label on several branches (an authorization for a repair or for a
          // replacement): every content is kept, so the role reads which one its facts call for
          const key = `${m.from}>${m.to}>${label}`; const text = String(m.content).slice(0, 240);
          if (!descriptionsBy[key]) descriptionsBy[key] = text;
          else if (!descriptionsBy[key].split('; or, on another branch: ').includes(text)) descriptionsBy[key] += `; or, on another branch: ${text}`;
        }
        errors.push(...facts.problems(m, `${at} (${label})`));
        const f = facts.fieldsOf(m);
        if (f || factSpecs.has(label)) {
          const before = factSpecs.get(label);
          if (before !== undefined && JSON.stringify(before) !== JSON.stringify(f || null)) {
            errors.push(`${at}: ${label} is sent in several places with different fields; give every copy the same fields`);
          }
          factSpecs.set(label, f || null);
        }
        // a label's checks hold wherever it is sent: copies with different checks are refused (merging them
        // would apply one branch's check in another, e.g. "the order total equals A's quote" in B's branch)
        const ownChecks = JSON.stringify([...new Set(Array.isArray(m.checks) ? m.checks : [])].sort());
        if (checkSeen.has(label) && checkSeen.get(label) !== ownChecks) {
          errors.push(`${at}: ${label} is sent in several places with different "checks"; give each place its own label, or the same checks`);
        }
        checkSeen.set(label, ownChecks);
        if (Array.isArray(m.checks) && m.checks.length) checkSpecs.set(label, [...new Set(m.checks)]);
      } else if (k === 'decision') {
        const d = s.decision || {};
        if (!roleSet.has(d.by)) errors.push(`${at}: decision by unknown role ${d.by}`);
        if (!Array.isArray(d.branches) || !d.branches.length) { errors.push(`${at}: decision without branches`); return; }
        ids.set(d, nextId++);
        // R1: a decision either routes on values (every branch has "if") or is the role's judgement (none has)
        const own = d.branches.filter((b) => !b.honest);
        const kind = d.route ? 'routing' : routing.kindOfDecision({ branches: own });
        if (kind === 'mixed') {
          const withIf = own.filter((b) => b.if !== undefined).map((b) => `"${String(b.when || '').slice(0, 60)}"`);
          const without = own.filter((b) => b.if === undefined).map((b) => `"${String(b.when || '').slice(0, 60)}"`);
          errors.push(`${at}: the decision by ${d.by} mixes conditions and judgement: ${withIf.join(', ')} ${withIf.length > 1 ? 'have' : 'has'} "if", ` +
            `${without.join(', ')} ${without.length > 1 ? 'have' : 'has'} none. A decision either routes on values (every branch has "if", ` +
            'and the program takes the branch whose condition holds) or is a role\'s judgement (no branch has "if": the role chooses, ' +
            'and may say it cannot decide). Split it in two: route on the values first, then, in the branch where a role must judge, ' +
            'add a decision by that role without "if"');
        } else if (kind === 'routing') {
          d.route = true;
          routes.push({ d, at, own });
        } else {
          // R7: a judgement branch whose words state a condition on values gives
          // an outcome the values fix; the role's choice must not reach it outside that condition. So either the
          // values route (every branch "if"), or the branch's first message carries a guard ("checks") that the gate
          // enforces on the outcome
          for (const b of own) {
            const words = routing.statedValueCondition(b.when);
            const first = firstMessageOf(b.steps);
            if (!words || !first || (Array.isArray(first.checks) && first.checks.length) ||
                boundedIterationGuard(b, scope)) continue;
            const msg = `${at}: the branch "${String(b.when || '').slice(0, 60)}" of the judgement by ${d.by} states a condition on values ` +
              `("${words}"), but ${first.label} carries no check of it. When the intent fixes this outcome by the values, route on them ` +
              `(an "if" on every branch, and a decision by ${d.by} without "if" inside the branch where it still judges); when it is ` +
              `${d.by}'s choice within that condition, give ${first.label} a "checks" entry that states the condition, so the gate ` +
              'refuses this outcome outside it';
            const into = valueGuards ? errors : notes;
            if (!into.includes(msg)) into.push(msg);
          }
        }
        d.branches.forEach((b, j) => {
          if (b.if !== undefined) {
            if (typeof b.if !== 'string') errors.push(`${at}.branch${j}: "if" must be an expression in a string`);
            else { try { conditionRefs.push({ at: `${at}.branch${j}`, refs: facts.refsOf(b.if), src: b.if }); } catch (e) { errors.push(`${at}.branch${j}: "if" ${JSON.stringify(b.if)}: ${e.message}`); } }
          }
          check(b.steps || [], scope, `${at}.branch${j}`);
        });
      } else if (k === 'loop') {
        const name = pascal(s.loop.name) || 'Loop';
        if (scope.some((x) => x.base === name)) errors.push(`${at}: loop ${name} inside a loop of the same name`);
        // loops that share a name elsewhere (in a row, or in other branches) get unique names
        const seenN = (nameCount.get(name) || 0) + 1;
        nameCount.set(name, seenN);
        const unique = seenN === 1 ? name : freshLoop(name, seenN);
        loopNames.set(s.loop, unique);
        if (s.loop.redo === true) redoLoopNames.add(unique);
        if (s.loop.max === 'unbounded') loopMax.set(unique, Infinity);   // the intent sets no limit: no cap in the protocol
        else if (s.loop.max !== undefined) {
          const n = Number(s.loop.max);
          if (!Number.isInteger(n) || n < 1 || n > 20) errors.push(`${at}: loop ${name} max must be a whole number from 1 to 20, or "unbounded"`);
          else loopMax.set(unique, n);
        }
        check(s.loop.steps || [], [...scope, { base: name, unique, loop: s.loop }], `${at}.loop`);
      } else if (k === 'repeat') {
        const target = [...scope].reverse().find((x) => x.base === pascal(s.repeat));
        if (!target) errors.push(`${at}: repeat ${s.repeat} outside that loop`);
        else repeatTarget.set(s, target.unique);
        if (i !== steps.length - 1) notes.push(`${at}: steps after repeat ${s.repeat} are unreachable; dropped`);
      }
    });
  })(workflow.steps, [], 'steps');
  // every Label.field that a condition or a check names must be a field of that message
  // Label.times_sent is how many times the workflow's message Label was sent so far in the run (a counted
  // condition, e.g. "RevisedDraft.times_sent >= 2"): the program counts it, no role states it
  const fieldExists = (ref) => { const [l, f] = ref.split('.'); const spec = factSpecs.get(plainLabel(l));
    return f === facts.TIMES_SENT ? used.has(plainLabel(l)) : Boolean(spec && spec[f]); };
  for (const c of [...conditionRefs, ...[...checkSpecs.entries()].flatMap(([l, list]) => list.map((src) => {
    try { return { at: `the checks of ${l}`, refs: facts.refsOf(src), src }; } catch (e) { return { at: l, refs: [], src }; }
  }))]) {
    const bad = c.refs.filter((r) => !fieldExists(r));
    if (bad.length) errors.push(`${c.at}: "${c.src}" names ${bad.join(', ')}, which is not a field of that message; declare it in the message's "fields"`);
    else {
      const kind = (ref) => { const [l, f] = ref.split('.'); const spec = factSpecs.get(plainLabel(l));
        return f === facts.TIMES_SENT ? 'int' : routing.valueKind(spec && spec[f]); };
      for (const p of new Set(routing.datesProblems(c.src, kind))) errors.push(`${c.at}: "${c.src}": ${p}`);
    }
  }
  if (errors.length) return { ok: false, errors, notes };
  errors.push(...routingProblems(routes, workflow, factSpecs, roles));
  if (errors.length) return { ok: false, errors, notes };

  // 2. tail form
  let count = 0;
  function build(steps, rest) {
    if (++count > maxNodes) throw new CompileError(`more than ${maxNodes} nodes after flattening`);
    if (!steps.length) return rest.length ? build(rest[0], rest.slice(1)) : { t: 'end' };
    const [s, ...tail] = steps; const k = kindOf(s);
    if (k === 'work') return build(tail, rest);
    if (k === 'message') {
      return { t: 'msg', from: s.message.from, to: s.message.to, label: labelOf(s.message.label), src: s.message,
        payload: facts.payloadOf(s.message) || 'content: String', ...(s.message.relay ? { relay: true } : {}), ...(s.message.interim ? { interim: true } : {}),
        ...(s.message.restates ? { restates: s.message.restates } : {}), ...(s.message.helperRedo ? { helperRedo: s.message.helperRedo } : {}),
        next: build(tail, rest) };
    }
    if (k === 'repeat') return { t: 'continue', name: repeatTarget.get(s) || pascal(s.repeat) };
    if (k === 'loop') return { t: 'rec', name: loopNames.get(s.loop), body: build(s.loop.steps || [], [tail, ...rest]) };
    const d = s.decision;
    if (d.branches.length === 1) {
      notes.push(`decision by ${d.by} has one branch; inlined`);
      return build([...(d.branches[0].steps || []), ...tail], rest);
    }
    return { t: 'choice', at: d.by, did: ids.get(d), bounded: new Map(), ...(d.auto ? { auto: true } : {}), ...(d.route ? { route: true } : {}),
      ...(d.helper ? { helper: true } : {}),
      branches: d.branches.map((b, i) => ({ when: b.when, idx: i, honest: b.honest, tag: b.tag, of: b.of, end: Boolean(b.end), src: b,
        g: build(b.steps || [], b.end ? [] : [tail, ...rest]) })) };
  }
  let g;
  try { g = build(workflow.steps, []); } catch (e) {
    if (e instanceof CompileError) return { ok: false, errors: [e.message], notes };
    throw e;
  }

  // 2b. the intent's rules, checked on every path (see checkRules)
  if (requireRules && !Array.isArray(source.rules)) {
    return { ok: false, errors: ['list every "must" of the intent in "rules", each with the message that carries it out ' +
      '(an empty list if the intent states no rule)'], notes };
  }
  const findings = ruleFindings(g, Array.isArray(source.rules) ? source.rules : [], labelOf);
  if (findings.length) {
    const rejected = { ok: false, errors: findings.map((f) => f.error), notes };
    if (!repairRules) return rejected;
    // the repair never changes who receives the final result: it is pinned to the one of the
    // workflow as written (the added steps would change its last message)
    if (!repaired.length) {
      const result = resultOf(source);
      if (result) source.result = result;
    }
    // mend the first broken rule that can be mended, and compile again (every rule is checked
    // again); a rule that cannot be mended keeps the reason why
    let fix = null;
    for (const f of findings) {
      if (fix || !f.kind) continue;
      if (repaired.length >= MAX_REPAIRS) { f.why = `the compiler stopped after adding ${MAX_REPAIRS} steps (each added step needed another)`; continue; }
      const out = repairRule(source, f, origin);
      if (out.fix) fix = out.fix; else f.why = out.why;
    }
    if (!fix) {
      // only the rules still broken, each with why the compiler could not mend it
      const own = new Set(options.brokenAtStart || findings.map((f) => f.index));
      return { ok: false, notes, ruleFailures: findings, errors: [...findings.map((f) => f.error +
        (own.has(f.index) ? '' : ' (it is broken only by the steps the compiler added for other rules)') +
        (f.why ? ` The compiler could not add the step itself: ${f.why}.` : '')),
      ...(repaired.length ? [mendedNote(repaired, findings)] : [])] };
    }
    const again = compile(source, givenRoles, { ...options, repaired: [...repaired, fix],
      brokenAtStart: options.brokenAtStart || findings.map((f) => f.index) });
    if (again.ok || repaired.length || again.ruleFailures) return again;
    // the added steps broke something else (a loop that never ends, a protocol too large)
    return { ...rejected, errors: [...rejected.errors, `The compiler tried to add the missing steps, but then: ${again.errors[0]}`] };
  }

  // 3. bounds: in loop L, a branch whose every path leads back to L is bounded. A loop defined
  // inside the branch is neutral (its repeats get its own bound; its exits are checked like the
  // rest); a `continue` to any other loop is not. So a branch leads back to at most one loop and
  // carries one bound. Set again after unrolling (3b), on the copies as they are.
  // A bound on a business choice skips another role's "not yet", but still needs a business exit.
  const backTo = (n, L, inside = new Set(), limit = null) => (n.t === 'msg' ? backTo(n.next, L, inside, limit)
    : n.t === 'choice' ? n.branches.every((b) => (b.honest && (n.auto || (limit && limit !== n.at && b.honest === 'not_yet'))) || backTo(b.g, L, inside, limit))
      : n.t === 'rec' ? backTo(n.body, L, new Set([...inside, n.name]), limit)
        : n.t === 'continue' ? (n.name === L || inside.has(n.name)) : false);
  const reaches = (n, L) => (n.t === 'msg' ? reaches(n.next, L) : n.t === 'choice' ? n.branches.some((b) => reaches(b.g, L))
    : n.t === 'rec' ? reaches(n.body, L) : n.t === 'continue' && n.name === L);
  // as backTo, but a branch that stops honestly is no way out: every path that does not stop leads back
  // to L, and at least one does (used only to drop the repeating branches in a loop's last round)
  const repeatsOrStops = (n, L, inside = new Set()) => (n.t === 'msg' ? repeatsOrStops(n.next, L, inside)
    : n.t === 'choice' ? n.branches.some((b) => !(b.honest && stopsHere(b))) &&
      n.branches.every((b) => (b.honest && stopsHere(b)) || (n.auto && b.honest) || repeatsOrStops(b.g, L, inside))
      : n.t === 'rec' ? repeatsOrStops(n.body, L, new Set([...inside, n.name]))
        : n.t === 'continue' ? (n.name === L || inside.has(n.name)) : false);
  // sets `bounded` (branch -> loop) on every choice; returns the errors, each loop listed once
  function markBounds(root) {
    const never = new Set();
    const markRec = (rec) => (function walk(n) {
      if (n.t === 'msg') walk(n.next);
      // a "not yet" the compiler added by itself is not the loop's decision: a loop that ends only
      // through it still never ends by design
      else if (n.t === 'choice' && n.auto) n.branches.forEach((b) => walk(b.g));
      else if (n.t === 'choice') {
        const loose = n.branches.map((b) => backTo(b.g, rec.name, new Set(), n.at) && reaches(b.g, rec.name));
        const use = n.branches.every((b, i) => b.honest || loose[i]) ? n.branches.map((b) => backTo(b.g, rec.name)) : loose;
        n.branches.forEach((b, i) => (use[i] ? n.bounded.set(b.idx, rec.name) : walk(b.g)));
      }
      else if (n.t === 'rec') walk(n.body);
      else if (n.t === 'continue' && n.name === rec.name) never.add(aliases.get(rec.name) || rec.name);
    })(rec.body);
    (function each(n) {
      if (n.t === 'msg') each(n.next);
      else if (n.t === 'choice') { n.bounded = new Map(); n.branches.forEach((b) => each(b.g)); }
      else if (n.t === 'rec') { each(n.body); markRec(n); }
    })(root);
    return [...never].map((L) => `loop ${L} repeats with no decision on the way: it never ends`);
  }
  // every redo (copied, or in a loop) shares one budget per run with every other redo (the runtime counts the redo requests of the run and
  // closes the redo branches once it is spent; the fallback stop beside them is then open): without it, a decision after
  // a redone one had its own rounds again, more than comp K allows on a path (lib/instance.js found it)
  const markRedoBudget = (root) => (function each(n) {
    if (n.t === 'msg') each(n.next);
    else if (n.t === 'rec') each(n.body);
    else if (n.t === 'choice') {
      n.branches.forEach((b) => {
        const r = b.src && b.src.redo;
        // the loop encoding too: its loop bound may sit elsewhere (on a restatement's "can be sent", when the redo
        // site is a choice the compiler added), and then a redo request beyond the budget would still go out
        if (r && !r.input) { n.bounded.set(b.idx, 'RedoLoopBudget'); loopMax.set('RedoLoopBudget', Math.max(loopMax.get('RedoLoopBudget') || 0, r.of)); }
        each(b.g);
      });
    }
  })(root);
  errors.push(...markBounds(g));
  if (errors.length) return { ok: false, errors, notes };
  markRedoBudget(g);

  // 3b. nuScr rejects a loop continued from inside another loop ("Multiple recursions with
  // variables in choices"). Such an outer loop is unrolled: rounds + 1 copies of its body, each
  // `continue` leading to the next copy; the last copy drops the branches that repeat. The
  // bound is then structural, so that loop needs no @max.
  // Two ways out, like the Studio's compact confidence ladder: unroll the OUTER loop (its
  // copies multiply at every place a round can end) or unroll the INNER loops that contain the
  // outer loop's continue (usually small retry loops, so the copies stay few). Both are built
  // and the smaller protocol is kept.
  const crossesRec = (n, L, depth = 0) => (n.t === 'msg' ? crossesRec(n.next, L, depth)
    : n.t === 'choice' ? n.branches.some((b) => crossesRec(b.g, L, depth))
      : n.t === 'rec' ? crossesRec(n.body, L, depth + 1) : n.t === 'continue' ? (n.name === L && depth > 0) : false);
  // a loop whose body continues a loop that encloses it
  const continuesOuter = (rec) => {
    const own = new Set([rec.name]);
    const walk = (n, bound) => (n.t === 'msg' ? walk(n.next, bound)
      : n.t === 'choice' ? n.branches.some((b) => walk(b.g, bound))
        : n.t === 'rec' ? walk(n.body, new Set([...bound, n.name]))
          : n.t === 'continue' ? !bound.has(n.name) : false);
    return walk(rec.body, own);
  };
  let unrolled = 0;
  let strictLast = true;
  function clone(n, L, next, last, suffix, renames) {
    if (++count > maxNodes) throw new CompileError(`more than ${maxNodes} nodes after unrolling loop ${L}`);
    if (n.t === 'end') return { t: 'end' };
    if (n.t === 'continue') {
      if (n.name === L) {
        if (!next) throw new CompileError(`internal: loop ${L} continues in its last unrolled copy`);
        return next();
      }
      return { t: 'continue', name: renames.get(n.name) || n.name };
    }
    if (n.t === 'msg') return { ...n, next: clone(n.next, L, next, last, suffix, renames) };
    if (n.t === 'rec') {
      const name = `${n.name}${suffix}`;
      aliases.set(name, aliases.get(n.name) || n.name);
      return { t: 'rec', name, body: clone(n.body, L, next, last, suffix, new Map([...renames, [n.name, name]])) };
    }
    // the last round drops the branches that lead back to L (the bounds are set again afterwards);
    // an honest stop inside such a branch does not keep it: without it the branch only repeats, so the
    // intent's protocol drops it here, and keeping it for its stop would make its first business
    // message possible in a round the intent's protocol does not have (lib/conservative.js, C1)
    // (strict pruning; when it leaves a loop with no way to end, the unrolling is redone without it)
    let branches = n.branches.filter((b) => !(last && (strictLast ? repeatsOrStops(b.g, L) : backTo(b.g, L))));
    branches = branches.map((b) => ({ ...b, g: clone(b.g, L, next, last, suffix, renames) }));
    if (!branches.length) throw new CompileError(`loop ${L}: a decision has no branch left in the last round`);
    // a choice left with one branch becomes that branch, unless it is an honest stop: then it stays
    // a one-branch choice, so its notice still marks the stop
    if (branches.length === 1 && n.branches.length > 1 && !branches[0].honest) return branches[0].g;
    // each round gets its own notice labels, so an inner loop's @max budget is per round
    return { ...n, did: `${n.did}${suffix}`, bounded: new Map(), branches };
  }
  function unroll(rec) {
    const L = rec.name;
    const n = maxOf(L);
    if (!Number.isFinite(n)) throw new CompileError(`loop ${aliases.get(L) || L} is "unbounded", but nuScr needs it unrolled (a loop inside it continues it): give it a "max"`);
    // the suffix names the loop too: copies made by unrolling two different loops never share a
    // notice label (and so an @max budget) or a loop name
    const make = (k) => clone(rec.body, L, k <= n ? () => make(k + 1) : null, k === n + 1, k === 1 ? '' : `R${k}${L}`, new Map());
    unrolled += 1;
    return make(1);
  }
  function unrollAll(n, needs) {
    if (n.t === 'msg') return { ...n, next: unrollAll(n.next, needs) };
    if (n.t === 'choice') return { ...n, branches: n.branches.map((b) => ({ ...b, g: unrollAll(b.g, needs) })) };
    if (n.t === 'rec') return needs(n) ? unrollAll(unroll(n), needs) : { ...n, body: unrollAll(n.body, needs) };
    return n;
  }
  const size = (n) => (n.t === 'msg' ? 1 + size(n.next) : n.t === 'choice' ? n.branches.reduce((s, b) => s + size(b.g), 0)
    : n.t === 'rec' ? size(n.body) : 0);
  const anyCrossing = (n) => (n.t === 'msg' ? anyCrossing(n.next) : n.t === 'choice' ? n.branches.some((b) => anyCrossing(b.g))
    : n.t === 'rec' ? (crossesRec(n.body, n.name) || anyCrossing(n.body)) : false);
  // 3a. an unbounded loop continued only from inside one unbounded inner loop can be unrolled
  // neither way. It is rotated instead: the inner loop is where the outer body ends, so "start the
  // outer round again" is the outer body up to the inner loop, then the inner loop again:
  //   rec O { P; rec I { ... continue O ... } }  =>  P; rec I { ... P'; continue I ... }
  // where P' is a copy of P whose entry into I is `continue I`. Same behaviour, no crossing.
  let rotated = 0;
  function rotateOne(O) {
    if (Number.isFinite(maxOf(O.name))) return null;
    const tops = new Set(); let direct = false;
    (function walk(n, top) {
      if (n.t === 'msg') walk(n.next, top);
      else if (n.t === 'choice') n.branches.forEach((b) => walk(b.g, top));
      else if (n.t === 'rec') walk(n.body, top || n);
      else if (n.t === 'continue' && n.name === O.name) { if (top) tops.add(top); else direct = true; }
    })(O.body, null);
    if (direct || tops.size !== 1) return null;
    const [I] = tops;
    if (Number.isFinite(maxOf(I.name))) return null;
    const copy = (n, suffix, renames) => {
      if (++count > maxNodes) throw new CompileError(`more than ${maxNodes} nodes after rotating loop ${O.name}`);
      if (n === I) return { t: 'continue', name: I.name };
      if (n.t === 'end') return { t: 'end' };
      if (n.t === 'continue') return { t: 'continue', name: renames.get(n.name) || n.name };
      if (n.t === 'msg') return { ...n, next: copy(n.next, suffix, renames) };
      if (n.t === 'rec') {
        const name = `${n.name}${suffix}`;
        aliases.set(name, aliases.get(n.name) || n.name);
        return { t: 'rec', name, body: copy(n.body, suffix, new Map([...renames, [n.name, name]])) };
      }
      return { ...n, did: `${n.did}${suffix}`, bounded: new Map(), branches: n.branches.map((b) => ({ ...b, g: copy(b.g, suffix, renames) })) };
    };
    let k = 1;
    const again = (n) => (n.t === 'msg' ? { ...n, next: again(n.next) }
      : n.t === 'choice' ? { ...n, branches: n.branches.map((b) => ({ ...b, g: again(b.g) })) }
        : n.t === 'rec' ? { ...n, body: again(n.body) }
          : n.t === 'continue' && n.name === O.name ? copy(O.body, `T${++k}${O.name}`, new Map()) : n);
    const inner = { ...I, body: again(I.body) };
    const place = (n) => (n === I ? inner : n.t === 'msg' ? { ...n, next: place(n.next) }
      : n.t === 'choice' ? { ...n, branches: n.branches.map((b) => ({ ...b, g: place(b.g) })) }
        : n.t === 'rec' ? { ...n, body: place(n.body) } : n);
    rotated += 1;
    return place(O.body);
  }
  function rotateAll(n) {
    if (n.t === 'msg') return { ...n, next: rotateAll(n.next) };
    if (n.t === 'choice') return { ...n, branches: n.branches.map((b) => ({ ...b, g: rotateAll(b.g) })) };
    if (n.t !== 'rec') return n;
    const own = { ...n, body: rotateAll(n.body) };
    return rotateOne(own) || own;
  }
  if (anyCrossing(g)) {
    try { g = rotateAll(g); } catch (e) {
      if (!(e instanceof CompileError)) throw e;
      return { ok: false, errors: [e.message], notes };
    }
    if (rotated) {
      notes.push(`${rotated} unbounded loop(s) restarted from inside an inner loop: rotated into the inner loop ` +
        '(nuScr cannot continue an outer loop from inside an inner one)');
      const never = markBounds(g);
      if (never.length) return { ok: false, errors: never, notes };
    }
  }
  let unrolledBy = null;
  if (anyCrossing(g)) {
    const tries = [];
    for (const [name, needs] of [['inner', continuesOuter], ['outer', (r) => crossesRec(r.body, r.name)]]) {
      if (strategy !== 'auto' && strategy !== name) continue;
      const before = { count, unrolled };
      for (const strict of [true, false]) {
        strictLast = strict;
        try {
          unrolled = 0;
          const t = unrollAll(g, needs);
          // a loop that the strict pruning left with no way to end: only an honest stop ended it, so keep that stop
          if (strict && markBounds(t).length) throw new CompileError('strict pruning left a loop with no end');
          tries.push({ name, g: t, size: size(t), unrolled, strict });
          break;
        } catch (e) {
          if (!(e instanceof CompileError)) throw e;
        }
        count = before.count;
      }
      count = before.count;                 // each try has its own node budget
    }
    if (!tries.length) return { ok: false, errors: [`the loops are nested too deeply to unroll within ${maxNodes} nodes`], notes };
    // a redo loop inside a loop of the workflow (the loop encoding) is unrolled itself, so the workflow's own loop keeps
    // its @max budget (conservative.js C5); the smaller unrolling otherwise
    // (when that is not possible, this encoding fails here and the size fallback goes on to fewer rounds)
    const redoLoops = (function hasRedoLoop(n) {
      return n.t === 'msg' ? hasRedoLoop(n.next) : n.t === 'choice' ? n.branches.some((b) => hasRedoLoop(b.g))
        : n.t === 'rec' ? isRedoLoop(n.name) || hasRedoLoop(n.body) : false;
    })(g);
    const inner = tries.find((t) => t.name === 'inner');
    if (redoLoops && !inner && strategy === 'auto') {
      return { ok: false, errors: [`the loops are nested too deeply to unroll within ${maxNodes} nodes (a redo loop inside a loop of the workflow)`], notes };
    }
    const best = redoLoops && inner ? inner : tries.sort((a, b) => a.size - b.size)[0];
    g = best.g;
    unrolledBy = best.name;
    notes.push(`${best.unrolled} ${best.name} loop(s) unrolled into one copy per round ` +
      '(nuScr cannot continue an outer loop from inside an inner one)');
    // the bounds of the loops that are left, on the copies as they now are
    const never = markBounds(g);
    if (never.length) return { ok: false, errors: never, notes };
    markRedoBudget(g);
  }
  // stop before the notices (the slow part) when the protocol is already too large
  if (!fits(g)) return { ok: false, errors: [TOO_BIG], notes };

  // 4. notices (bottom-up), with nuScr-style projection and full merge
  const notices = {}; const boundLabels = {};   // notice label -> {by, when}
  const boundGroups = {};                 // bounded label -> loop: every repeating branch of a loop shares one budget
  const infoTags = new Map();
  const involved = (n, Q) => (n.t === 'msg' ? (n.from === Q || n.to === Q || involved(n.next, Q))
    : n.t === 'choice' ? (n.at === Q || n.branches.some((b) => involved(b.g, Q)))
      : n.t === 'rec' ? involved(n.body, Q) : false);
  function proj(n, Q, dead = new Set()) {
    if (n.t === 'end') return { k: 'end' };
    if (n.t === 'continue') return dead.has(n.name) ? { k: 'end' } : { k: 'var', name: n.name };
    if (n.t === 'msg') {
      if (n.from === Q) return { k: 'sel', br: { [`${n.to}!${n.label}`]: proj(n.next, Q, dead) } };
      if (n.to === Q) return { k: 'bra', from: n.from, br: { [n.label]: proj(n.next, Q, dead) } };
      return proj(n.next, Q, dead);
    }
    if (n.t === 'rec') {
      if (!involved(n.body, Q)) return proj(n.body, Q, new Set([...dead, n.name]));
      return { k: 'rec', name: n.name, body: proj(n.body, Q, dead) };
    }
    const ps = n.branches.map((b) => proj(b.g, Q, dead));
    if (n.at === Q) {
      const br = {};
      for (const p of ps) {
        if (p.k !== 'sel') throw new CompileError(`internal: chooser ${Q} does not send first`);
        for (const [key, t] of Object.entries(p.br)) {
          if (key in br) throw new CompileError(`internal: ${Q} sends ${key} first in two branches`);
          br[key] = t;
        }
      }
      return { k: 'sel', br };
    }
    return ps.reduce((a, b) => merge(a, b));
  }
  const canon = (t) => JSON.stringify(t, (k, v) => (v && typeof v === 'object' && !Array.isArray(v)
    ? Object.fromEntries(Object.entries(v).sort()) : v));
  function merge(a, b) {
    if (canon(a) === canon(b)) return a;
    if (a.k === 'bra' && b.k === 'bra' && a.from === b.from) {
      const br = { ...a.br };
      for (const [l, t] of Object.entries(b.br)) br[l] = l in br ? merge(br[l], t) : t;
      return { k: 'bra', from: a.from, br };
    }
    throw new MergeFail();          // nuScr merges two loops only when they are identical
  }
  // the loops around a choice that a role takes no part in (light): for that role their "continue" is
  // an end (nuScr projects such a loop to end), so it does not keep the role's branches apart; forced
  // holds the loops a role was found to take part in after all (see broken)
  const deadFor = (stack, Q, forced) => (light
    ? new Set(stack.filter((r) => !forced.has(`${r.name}|${Q}`) && !involved(r.body, Q)).map((r) => r.name)) : new Set());
  const mergeable = (n, Q, dead = new Set()) => {
    try { n.branches.map((b) => proj(b.g, Q, dead)).reduce((x, y) => merge(x, y)); return true; } catch (e) {
      if (e instanceof MergeFail) return false;
      throw e;
    }
  };
  const firstKey = (n) => (n.t === 'msg' ? `${n.from}>${n.to}!${n.label}` : null);
  const tags = new Map();                 // `${did}/${idx}` -> label, shared by the copies of one decision
  function tagFor(n, b) {
    const key = `${n.did}/${b.idx}`;
    if (!tags.has(key)) {
      const sfx = String(n.did).replace(/^\d+/, ''); const t = (b.tag || tagOf(b.when, b.idx)) + sfx; let s = t; let i = 2;
      while (used.has(s)) s = `${t}${i++}`;
      used.add(s); tags.set(key, s);
    }
    return tags.get(key);
  }
  // put a message made by mk(next) just before the first node of g in which Q takes part (a message to
  // or from Q, a choice by Q, a loop that involves Q), or before the end of every path that has none
  function insertBefore(g, Q, mk) {
    if (g.t === 'end' || g.t === 'continue') return mk(g);
    if (g.t === 'msg') return (g.from === Q || g.to === Q) ? mk(g) : { ...g, next: insertBefore(g.next, Q, mk) };
    if (g.t === 'rec') return mk(g);                     // never inside a loop: the notice would repeat each round
    if (g.t === 'choice') return (g.at === Q || g.branches.some((b) => involved(b.g, Q))) ? mk(g)
      : { ...g, branches: g.branches.map((b) => ({ ...b, g: insertBefore(b.g, Q, mk) })) };
    return mk(g);
  }
  function fix(n, stack = [], forced = new Set()) {
    if (n.t === 'msg') { fix(n.next, stack, forced); return; }
    if (n.t === 'rec') { fix(n.body, [...stack, n], forced); return; }
    if (n.t !== 'choice') return;
    n.branches.forEach((b) => fix(b.g, stack, forced));
    const R = n.at;
    const need = roles.filter((Q) => Q !== R && !mergeable(n, Q, deadFor(stack, Q, forced)));
    const keys = n.branches.map((b) => firstKey(b.g));
    // nuScr: every branch starts with a message from the decider, to one and the same role
    const chooserFirst = n.branches.every((b) => b.g.t === 'msg' && b.g.from === R) && new Set(keys).size === keys.length &&
      new Set(n.branches.map((b) => b.g.to)).size === 1;
    // an honest branch always gets a notice: the runtime finds the branch by that label
    if (!need.length && (!chooserFirst || n.bounded.size || n.branches.some((b) => b.honest))) {
      const pick = roles.find((Q) => Q !== R && n.branches.some((b) => involved(b.g, Q))) || roles.find((Q) => Q !== R);
      need.push(pick);
    }
    if (!need.length) return;
    for (const b of n.branches) {
      const tag = tagFor(n, b); const bounded = n.bounded.has(b.idx);
      const stop = stopsHere(b);
      let head = b.g;
      // the branch's own first message when the decider sends it (a process role reports its
      // outcome by it: the runtime picks the notice whose branch opens with that outcome)
      const first = b.g && b.g.t === 'msg' && b.g.from === R && !b.g.notice ? { first: b.g.label } : {};
      const record = (label) => {
        notices[label] = { by: R, when: String(b.when || '').slice(0, 240),
          branch: tag, ...first, ...(b.honest ? { kind: b.honest, stop } : {}), ...(n.route ? { route: true } : {}),
          ...(b.src && b.src.guards ? { guards: b.src.guards } : {}), ...(b.src && b.src.if ? { if: b.src.if } : {}),
          ...(b.src && b.src.redo ? { redo: b.src.redo } : {}), ...(b.src && b.src.fallback ? { fallback: true } : {}), ...(b.src && b.src.spent ? { spent: true } : {}),
          ...(n.helper ? { helper: true } : {}), ...(b.src && b.src.asksHelper ? { asksHelper: true } : {}),
          ...(b.src && b.src.redoFrom ? { redoFrom: b.src.redoFrom } : {}) };
        const next = stop ? 'the process stops' : b.honest === 'not_decided' ? 'a re-check follows' : 'the next step follows';
        const then = !stop && hasEnd(b.g) ? `${next}; it may end the process` : next;
        descriptions[label] = n.route && b.honest === 'not_decided'
          ? `the program could not route: a value the conditions read is not supplied, or a loop limit closed the branch they choose (${then})`
          : n.route
            ? `the program took the branch: ${String(b.when || label).slice(0, 200)}` + (b.src && b.src.if ? ` (it checked: ${b.src.if})` : '')
          : b.src && b.src.redo && b.src.redo.input
            ? `choose this if ${b.src.redo.label} from ${b.src.redo.from} cannot be accepted as it is: say in the payload what is ` +
              `wrong or missing; ${b.src.redo.from} is asked to revise it, and you are asked again (round ${b.src.redo.round} of ${b.src.redo.of})`
          : b.src && b.src.redo
            ? `choose this only if you cannot ${b.honest === 'not_yet' ? `send ${b.of}` : 'decide'} honestly from the facts you hold: ` +
              `${b.src.redo.from} is asked to send ${b.src.redo.label} again, checked, and you are asked again ` +
              (b.src.redo.loop ? `(at most ${b.src.redo.of} such requests in this run)` : `(round ${b.src.redo.round} of ${b.src.redo.of})`) +
              '; put what is missing or in conflict in the payload'
          : b.src && b.src.nothingMore
            ? `choose this if you cannot send ${b.of} honestly, or if you hold nothing that answers why you were asked (the ` +
              `reason is in the request you received): say which in the payload (${then})`
          : b.honest === 'not_decided'
          ? `choose this only if no other option is honest; put the facts in the payload (${then})`
          : b.honest === 'not_yet'
            ? `${b.of} cannot be sent honestly yet; put the reason in the payload (${then})`
            : `${R} chose the branch: ${String(b.when || label).slice(0, 200)}` +
              (b.src && b.src.if ? ` (the program checks: ${b.src.if})` : '');
      };
      // lazy notices: the first notice opens the branch (nuScr and the runtime find the branch by it);
      // every other role is told just before its first part in the branch (or at the branch's end),
      // so no role learns the outcome before the messages the intent says must come first
      const lazy = lazyNotices && !b.honest;            // honest stops keep every notice at the head (the runtime relies on it)
      const late = lazy ? need.slice(1) : [];
      const early = lazy ? need.slice(0, 1) : need;
      for (const Q of late) {
        const idx = need.indexOf(Q);
        let label = tag;
        if (bounded && idx > 0) {
          if (!infoTags.has(tag)) {
            let info = `${tag}Info`; let k = 2;
            while (used.has(info)) info = `${tag}Info${k++}`;
            used.add(info); infoTags.set(tag, info);
          }
          label = infoTags.get(tag);
        }
        const mk = (next) => ({ t: 'msg', from: R, to: Q, label, payload: 'note: String', notice: true, next });
        head = insertBefore(head, Q, mk);
        record(label);
      }
      for (let i = early.length - 1; i >= 0; i--) {
        let label = tag;
        if (bounded && i > 0) {
          if (!infoTags.has(tag)) {
            let info = `${tag}Info`; let k = 2;
            while (used.has(info)) info = `${tag}Info${k++}`;
            used.add(info); infoTags.set(tag, info);
          }
          label = infoTags.get(tag);
        }
        head = { t: 'msg', from: R, to: early[i], label, payload: 'note: String', notice: true, next: head };
        record(label);
      }
      // every redo loop shares one budget: the path's redo rounds (the loop encoding, comp k)
      if (bounded) { boundLabels[tag] = maxOf(n.bounded.get(b.idx)); boundGroups[tag] = isRedoLoop(n.bounded.get(b.idx)) ? 'RedoLoop' : n.bounded.get(b.idx); }
      b.g = head;
    }
  }
  const cloneG = (n) => (n.t === 'msg' ? { ...n, next: cloneG(n.next) } : n.t === 'rec' ? { ...n, body: cloneG(n.body) }
    : n.t === 'choice' ? { ...n, branches: n.branches.map((b) => ({ ...b, g: cloneG(b.g) })) } : { ...n });
  // a role first judged out of a loop may get a notice inside it later (an outer choice): check the
  // finished tree with the loops each role really takes part in, and redo with those loops kept
  function broken(n, stack = [], out = []) {
    if (n.t === 'msg') return broken(n.next, stack, out);
    if (n.t === 'rec') return broken(n.body, [...stack, n], out);
    if (n.t !== 'choice') return out;
    n.branches.forEach((b) => broken(b.g, stack, out));
    for (const Q of roles) if (Q !== n.at && !mergeable(n, Q, deadFor(stack, Q, new Set()))) out.push(...stack.filter((r) => involved(r.body, Q)).map((r) => `${r.name}|${Q}`));
    return out;
  }
  try {
    let done = false;
    if (light) {
      const base = cloneG(g); const forced = new Set();
      for (let tries = 0; tries < 50 && !done; tries++) {
        const t = cloneG(base);
        fix(t, [], forced);
        const bad = broken(t).filter((k) => !forced.has(k));
        if (!bad.length) { g = t; done = true; } else bad.forEach((k) => forced.add(k));
      }
    }
    if (!done) fix(g);
  } catch (e) {
    if (e instanceof CompileError) return { ok: false, errors: [e.message], notes };
    throw e;
  }
  // an earlier try may have named notices the finished tree does not send
  const sentLabels = new Set();
  (function walk(n) {
    if (n.t === 'msg') { sentLabels.add(n.label); walk(n.next); } else if (n.t === 'rec') walk(n.body);
    else if (n.t === 'choice') n.branches.forEach((b) => walk(b.g));
  })(g);
  for (const m of [notices, boundLabels, boundGroups]) for (const l of Object.keys(m)) if (!sentLabels.has(l)) delete m[l];

  // 4a. branch conditions by the label that opens the branch (a notice, or the chooser's first message)
  const conditions = {}; const condErrors = new Set();
  (function walkConditions(n) {
    if (n.t === 'msg') walkConditions(n.next);
    else if (n.t === 'rec') walkConditions(n.body);
    else if (n.t === 'choice') {
      for (const b of n.branches) {
        // the label that opens this branch only: a notice, or the branch's own first message (an
        // empty branch's first label belongs to the steps after the decision, shared with others)
        if (b.src && b.src.if) {
          const first = (Array.isArray(b.src.steps) ? b.src.steps : []).find((x) => kindOf(x) === 'message');
          if (b.g.t === 'msg' && (b.g.notice || (first && plainLabel(first.message.label) === b.g.label && b.g.from === n.at))) {
            conditions[b.g.label] = b.src.if;
          } else {
            condErrors.add(`the decision by ${n.at}: the branch "${String(b.when || '').slice(0, 60)}" has "if" but no message ` +
              'of its own to close; give it a first step from the decider, or keep its "not decided" option');
          }
        }
        walkConditions(b.g);
      }
    }
  })(g);

  if (condErrors.size) return { ok: false, errors: [...condErrors], notes };

  // 4b. the order rules again, in the order the run really follows (see causalFindings)
  const races = causalFindings(g, Array.isArray(source.rules) ? source.rules : [], labelOf);
  if (races.length) return { ok: false, errors: races.map((f) => f.error), notes };

  // 5. emit: the repeating branches of one loop share its budget, written as `// @max A,B n`
  const groupOf = {};
  for (const [label, loop] of Object.entries(boundGroups)) (groupOf[loop] = groupOf[loop] || []).push(label);
  const boundGroupLists = Object.fromEntries(Object.entries(boundGroups).map(([label, loop]) => [label, groupOf[loop]]));
  // relays: hand-offs the program sends; stopMarks: the interim result that ends every honest
  // stop path (the runtime reads it as "this run stopped honestly")
  const relays = {}; const stopMarks = {}; const restatements = {};
  (function collectMarks(n) {
    if (n.t === 'msg') {
      if (n.relay) relays[n.label] = n.helperRedo ? { redo: n.helperRedo } : true;   // the helper's request names the step
      if (n.restates) restatements[n.label] = n.restates;
      if (n.interim) stopMarks[n.label] = true;
      collectMarks(n.next);
    } else if (n.t === 'choice') n.branches.forEach((b) => collectMarks(b.g));
    else if (n.t === 'rec') collectMarks(n.body);
  })(g);
  const maxNote = (n) => (boundLabels[n.label] && n.notice
    ? (Number.isFinite(boundLabels[n.label]) ? `// @max ${boundGroupLists[n.label].join(',')} ${boundLabels[n.label]}`
      : `// @unbounded ${boundGroupLists[n.label].join(',')}`) : null);
  const lines = fits(g, maxNote);
  if (!lines) return { ok: false, errors: [TOO_BIG], notes };
  let name = pascal(workflow.workflow_name).slice(0, 60) || 'Workflow';
  if (!/^[A-Za-z]/.test(name)) name = `W${name}`;
  const text = `global protocol ${name}(${roles.map((r) => `role ${r}`).join(', ')}) {\n${lines.join('\n')}\n}\n`;
  // workflow: the JSON that was compiled (with the steps the rule repair added, if any)
  const factsOut = Object.fromEntries([...factSpecs.entries()].filter(([, f]) => f));
  const out = { ok: true, source: text, roles, notices, bounds: boundLabels, boundGroups: boundGroupLists, relays, stopMarks, restatements, descriptions, descriptionsBy,
    notes, lines: lines.length, unrolledBy, honest, repaired, workflow: source,
    facts: factsOut, checks: Object.fromEntries(checkSpecs), conditions, keepIndependent,
    redo: Number.isInteger(source.redo) && source.redo >= 0 ? source.redo : redo, autoNotYet, restateNotYet, returnInput,
    helper: helperRole, redoScope, redoEncoding, roleKinds, redoLost: (honest && workflow.redoLost) || [] };
  // the labels kept from a redo only because a rule cites them, though their name is no effect (a request, a note): the
  // intent decides, so the compiler only names them; a "not_outcomes" entry with its reason lets a stuck role ask again
  if (honest && redoScope === 'outcomes' && out.redo > 0) {
    const effects = effectsOf(source);
    const cited = [...outcomesOf(source)].filter((l) => !effects.has(l) && !(Array.isArray(source.outcomes) && source.outcomes.map(plainLabel).includes(l)));
    if (cited.length) {
      notes.push(`not asked again, as outcomes a rule cites: ${cited.join(', ')}. When the intent says that sending one of them again ` +
        'changes no outcome (a request, a note), list it in "not_outcomes" with that reason, and a role that cannot go on may ask for it again');
    }
  }
  if (!stopChecks || !honest) return out;
  const stops = stopFindings(out, source, givenRoles, options);
  return stops.length ? { ok: false, errors: stops, notes } : out;
}

// 6. the stops (stopChecks; on in `stjp plan` / `stjp run`): every honest stop of the compiled protocol is checked against
// the workflow without honest options, by lib/conservative.js. Refused: a business step written only inside "not decided" /
// "not yet" that no rule cites (C1), a business step after a stop that is not such a cited compensation (C2), and a stop
// path that leaves an every-ending rule unmet (C6; see lib/obligations.js). The workflow without honest options must
// compile for the check to apply (a loop that only an honest stop ends has no such workflow; then the check is skipped).
function stopFindings(compiled, source, givenRoles, options) {
  const { obligations } = require('./obligations');
  const conservative = require('./conservative');
  const ob = obligations(source);
  const base = compile(ob.base, givenRoles, { ...options, honest: false, stopChecks: false, requireRules: false,
    repairRules: false, repaired: [], unroll: compiled.unrolledBy || 'auto' });
  if (!base.ok) { compiled.notes.push('the stop check was skipped: the workflow without its honest options does not compile'); return []; }
  const v = conservative.check(base, compiled, { final: ob.final, compensations: ob.compensations, onStop: ob.onStop });
  const shown = (f) => (f.path.length ? ` Example path: ${f.path.map((k) => k.split(':').pop()).join(' > ')}.` : '');
  const errors = [];
  for (const f of v.findings) {
    const label = (/(\w+) is (?:not an interaction|a business message sent after|a compensation)/.exec(f.message.split(':').pop()) || [])[1];
    // a step in an honest list that loops back (a re-check the author designed) is not a stop: noted, not refused
    if (f.kind === 'C1' && /not an interaction/.test(f.message) && !f.afterStop) {
      compiled.notes.push(`stop check: ${label} is written only inside honest steps that go on (a re-check): new behaviour the author chose`);
    } else if (f.kind === 'C1' && /not an interaction/.test(f.message)) {
      errors.push(`${label} is written only inside "not decided" / "not yet" steps that stop the process, and no rule cites it. If the intent asks for it ` +
        'when the process stops (a compensation: release, refund, return), cite it in a rule that must hold on every ending ' +
        `("every_ending": true); otherwise remove it from the honest steps.${shown(f)}`);
    } else if (f.kind === 'C1' && /compensation/.test(f.message)) {
      errors.push(`${label} is a compensation, allowed only after a stop, but it is sent before one.${shown(f)}`);
    } else if (f.kind === 'C2' && /after the process stopped/.test(f.message)) {
      errors.push(`${label} is a business step after the process stopped. Only a compensation a rule cites may follow a stop.${shown(f)}`);
    } else if (f.kind === 'C6') {
      errors.push(`a stop does not keep a rule that must hold on every ending: ${f.message.replace(/^.*every ending: /, '')}. ` +
        'Give that decision a "not_decided" list (or that message a "not_yet" list) with the step the rule names.' + shown(f));
    } else compiled.notes.push(`stop check: ${f.kind} ${f.message}`);
  }
  // stage 3: the redo and stop paths stay within the outcomes of the intent's
  // protocol (conservative.check in outcome mode: O1 prefixes, O2 complete runs, O4 every outcome still reached; Theorems
  // 1-3 of the design), with the outcomes declared and required by code (over-declaring is safe, Theorem 6).
  // A restated message of an outcome would be an outcome too (a second payment): its label is added as an outcome of its
  // own, which the intent's protocol never produces, so a path that restates an outcome is refused. With the default
  // redoScope no outcome is asked again; this keeps the opt-in 'effects' scope from passing the plan when it would.
  const outcomes = outcomesOf(source);
  for (const [again, of] of Object.entries(compiled.restatements || {})) if (outcomes.has(of)) outcomes.add(again);
  const vo = conservative.check(base, compiled, { final: ob.final, compensations: ob.compensations, onStop: ob.onStop, outcomes: [...outcomes] });
  for (const f of vo.findings) {
    if (f.kind === 'C6' || (f.kind === 'C1' && f.afterStop)) continue;   // what the strict check above already reports
    const msg = `the honest options leave the outcomes the intent allows (${f.kind}): ${f.message}.${shown(f)}`;
    if (!errors.includes(msg)) errors.push(msg);
  }
  // C7 (Theorem 5): every outcome keeps the fields and checks the author gave it, on every path the compiler added
  const same = (a, b) => JSON.stringify(a === undefined ? null : a) === JSON.stringify(b === undefined ? null : b);
  for (const l of outcomes) {
    if (!same((base.facts || {})[l], (compiled.facts || {})[l]) || !same((base.checks || {})[l], (compiled.checks || {})[l])) {
      errors.push(`the outcome ${l} has other fields or checks with the honest options than as written (C7)`);
    }
  }
  return errors;
}

// The protocol body's lines (indented two spaces); maxNote(msg) gives a `// @max` line or null.
// Stops with a TooBig error once the text passes the size limit.
class TooBig extends Error {}
function render(g, maxNote = () => null) {
  const lines = []; let bytes = 0;
  const push = (l) => {
    lines.push(l); bytes += l.length + 1;
    if (lines.length > MAX_PROTOCOL_LINES || bytes > MAX_PROTOCOL_BYTES) throw new TooBig();
  };
  const emit = (n, ind) => {
    if (n.t === 'end') return;
    if (n.t === 'continue') { push(`${ind}continue ${n.name};`); return; }
    if (n.t === 'msg') {
      const note = maxNote(n);
      if (note) push(`${ind}${note}`);
      push(`${ind}${n.label}(${n.payload}) from ${n.from} to ${n.to};`);
      emit(n.next, ind); return;
    }
    if (n.t === 'rec') { push(`${ind}rec ${n.name} {`); emit(n.body, `${ind}  `); push(`${ind}}`); return; }
    push(`${ind}choice at ${n.at} {`);
    n.branches.forEach((b, i) => { if (i) push(`${ind}} or {`); emit(b.g, `${ind}  `); });
    push(`${ind}}`);
  };
  emit(g, '  ');
  return lines;
}
// the protocol body's lines, or null when it is over the size limit
const fits = (g, maxNote) => {
  try { return render(g, maxNote); } catch (e) {
    if (e instanceof TooBig) return null;
    throw e;
  }
};


// A role's part of the workflow, read from the JSON itself: its own sends and receives, the
// decisions and loops around them, nothing else. Its size grows with the workflow, not with
// nuScr's tree form (which copies everything after a choice into each branch). Agents read
// this when their nuScr projection is too large, as the Studio gives agents Scribble's
// projection then; the gate still enforces the exact protocol.
function roleView(workflow, role, { rounds = 3 } = {}) {
  const lines = [];
  const lbl = (raw) => (IDENT.test(String(raw || '')) && !KEYWORDS.has(raw) ? raw : (pascal(raw) || 'Msg'));
  function walk(steps, ind) {
    const out = [];
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') {
        const m = s.message;
        const fl = facts.fieldsOf(m);
        const what = (m.content ? `: ${String(m.content).slice(0, 160)}` : '') +
          (fl ? ` [fields: ${Object.entries(fl).map(([n, f]) => `${n} (${facts.typeName(f.type)}, ${f.source}${f.may_be_missing ? ', may be missing' : ''})`).join(', ')}]` : '');
        if (m.from === role) out.push(`${ind}send ${lbl(m.label)} to ${m.to}${what}`);
        else if (m.to === role) out.push(`${ind}receive ${lbl(m.label)} from ${m.from}${what}`);
      } else if (k === 'work') {
        if (s.work.by === role) out.push(`${ind}work: ${String(s.work.what || '').slice(0, 160)}`);
      } else if (k === 'repeat') {
        out.push(`${ind}(back to the start of loop ${pascal(s.repeat)})`);
      } else if (k === 'loop') {
        const body = walk(s.loop.steps, `${ind}  `);
        if (body.some((l) => !/\(back to the start/.test(l))) {
          out.push(`${ind}loop ${pascal(s.loop.name)} (${s.loop.max === 'unbounded' ? 'repeats as often as needed' : `repeats at most ${s.loop.max || rounds} times`}):`, ...body);
        }
      } else if (k === 'decision') {
        const d = s.decision; const mine = d.by === role;
        const route = d.route || routing.kindOfDecision(d) === 'routing';
        const branches = (d.branches || []).map((b) => ({ when: b.when + (b.if ? ` [the program checks: ${b.if}]` : ''), end: b.end,
          body: walk(b.steps, `${ind}    `) }));
        if (!mine && branches.every((b) => b.body.every((l) => /\(back to the start/.test(l)))) continue;
        out.push(route ? `${ind}the program routes on the values (no one chooses); a message tells you which branch:`
          : mine ? `${ind}YOU decide, choose one branch:` : `${ind}${d.by} decides; a message tells you which branch:`);
        for (const b of branches) {
          out.push(`${ind}  - if ${String(b.when || 'otherwise').slice(0, 160)}:`,
            ...(b.body.length ? b.body : b.end ? [] : [`${ind}    (nothing for you in this branch)`]),
            ...(b.end ? [`${ind}    (the process ends here, with the reason)`] : []));
        }
      }
    }
    return out;
  }
  lines.push(...walk(workflow.steps, ''));
  return lines.join('\n');
}

module.exports = { allHonestMoves, HONEST_DEFAULTS, checkRules, compile, kindOf, outcomesOf, pascal, resultOf, roleView, rolesOf, withHonestOptions };
