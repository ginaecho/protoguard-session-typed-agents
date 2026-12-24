'use strict';
// Simulation-guided extension: from what simulated runs of a team show, to a changed workflow,
// by code, with no LLM. Three steps, each a pure function of its input:
//   findings(runs, workflow, compiled)  the typed findings of the simulated runs (ledger reading only)
//   triggers(findings, thresholds)      the sites whose evidence passes the thresholds
//   apply(workflow, sites, options)     the catalogue's rewrite of the workflow JSON at those sites
// and one check, verify(base, extended), that the result is a conservative extension of the
// intent's protocol (lib/conservative.js) and that nuScr accepts it.
//
// Finding kinds (every finding names a role and a site: a message it sends, or a decision it makes)
//   no_exit        the role answered {"blocked": ...} where its contract had no honest option
//   proceeded      a fault was planted for the role (scenario.faults) and it sent a business message anyway
//                  (the one the fault names in affects: a label, or 'decision' for its first decision)
//   unstable       on clean replicas with the same input, the decider chose different branches
//   missing_fact   a fault withheld a fact from the role, another role holds it, and the role stopped on it
//   decided_without a fact was withheld from the role (scenario.faults, with its holder) and the role decided without
//                  hearing from the holder; in outcome mode it triggers R5 (asking becomes an option, T7 of doc 04)
//   clean_stop     on clean data a role used its honest option (not decided / not yet): the protocol had a way out, so
//                  no rule applies; the role may lack a fact no role holds, or its brief may be wrong (reported)
//   no_change      role failed / livelock / step limit / stalled: the catalogue has no protocol rule for it
// Rules (the closed catalogue; a rule only adds options, it never removes a business option)
//   R1 not_yet   a send site gets "can_fail": true (its sender may answer "<Label>NotYet"; the process stops
//                honestly and the final recipient gets the interim result)
//   R2 undecided a decision site keeps its "not decided" branch (in targeted mode the other decisions lose it)
//   R3 recheck   a decision site with one feeding message gets one re-check ("recheck": true): the decider asks
//                the feeder once more, the feeder restates the message, the decision is asked again, then R2
//   R4 share     (only with options.share = 'auto') the holder of a withheld fact sends it to the role before the
//                site; an information-flow change, so it is never applied by default and is always reported
// Deliberation rules (outcome mode: the workflow names its "outcomes")
//   R5 evidence  before a decision, the decider may ask the holder of a missing fact for evidence (a sample) and decide
//                again; at most `max` rounds. Its messages are not outcomes, and it goes back to the same decision
//   R6 opinion   before a decision, the decider may ask an advisor role for an opinion and decide again; same bound
//   Both are deliberations in the sense of the Coq theorem: no outcome inside, back to the original continuation.
const { compile, kindOf, pascal, resultOf } = require('./compile');
const conservative = require('./conservative');

// a label as the compiler writes it
const lab = (l) => (/^[A-Za-z][A-Za-z0-9_]*$/.test(String(l || '')) ? String(l) : pascal(l));

const DEFAULT_THRESHOLDS = { unstableMinRuns: 5, unstableMinority: 0.2 };

// every decision and message of a workflow, with a key that is the same for all its copies
function sitesOf(workflow) {
  const decisions = []; const messages = [];
  (function walk(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') { messages.push(s.message); walk(s.message.not_yet); }
      if (k === 'loop') walk(s.loop.steps);
      if (k === 'decision') {
        decisions.push(s.decision);
        (s.decision.branches || []).forEach((b) => walk(b.steps));
        walk(s.decision.not_decided);
      }
    }
  })(workflow.steps);
  return { decisions, messages };
}
const decisionKey = (d) => `decision:${d.by}:${(d.branches || []).map((b) => String(b.when || '')).sort().join('|')}`;
const sendKey = (role, label) => `send:${role}:${label}`;
const firstSend = (steps, by) => {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'work') continue;
    if (k === 'message') return s.message.from === by ? lab(s.message.label) : null;
    return null;
  }
  return null;
};

// label -> the site it opens or is: a branch of a decision (by its notice, or by the decider's own first
// message of the branch), else a send of a message
function siteIndex(workflow, compiled) {
  const { decisions, messages } = sitesOf(workflow);
  const byLabel = new Map();   // label -> { site, branch }
  for (const [label, n] of Object.entries(compiled.notices || {})) {
    if (n.kind) continue;      // an honest option is not a business branch
    const d = decisions.find((x) => x.by === n.by && (x.branches || []).some((b) => String(b.when || '') === n.when));
    if (d) byLabel.set(label, { site: decisionKey(d), by: d.by, branch: n.when, decision: d });
  }
  for (const d of decisions) {
    for (const b of d.branches || []) {
      const l = firstSend(b.steps, d.by);
      if (l && !byLabel.has(l)) byLabel.set(l, { site: decisionKey(d), by: d.by, branch: String(b.when || ''), decision: d });
    }
  }
  const sends = new Map();     // label -> [message] of that label
  for (const m of messages) {
    const l = lab(m.label);
    if (!sends.has(l)) sends.set(l, []);
    sends.get(l).push(m);
  }
  return { byLabel, sends, decisions, messages };
}

// the site a role was at, from the labels it could send there
function siteAt(index, role, options) {
  for (const l of options || []) {
    const o = index.byLabel.get(l);
    if (o && o.by === role) return { site: o.site, type: 'decision', by: role };
  }
  for (const l of options || []) {
    if ((index.sends.get(l) || []).some((m) => m.from === role)) return { site: sendKey(role, l), type: 'send', role, label: l };
  }
  return null;
}

const isHonestLabel = (compiled, label) => Boolean(((compiled.notices || {})[label] || {}).kind) ||
  Boolean((compiled.stopMarks || {})[label]) || Boolean((compiled.relays || {})[label]) || /NotYet\d*$/.test(label);

// runs: [{ scenario: { name, clean, faults: [{ role, kind: 'conflict'|'missing'|'withheld', fact, holder, affects }] },
//          session, outcome }]  (outcome as runtime.run returns it)
function findings(runs, workflow, compiled) {
  const index = siteIndex(workflow, compiled);
  const out = [];
  const add = (f) => out.push({ id: out.length + 1, ...f });
  const choicesBy = new Map();   // scenario name -> site -> [branch per run]
  runs.forEach((run, r) => {
    const s = run.session || {}; const sc = run.scenario || {};
    const log = Array.isArray(s.log) ? s.log : [];
    const sends = log.filter((e) => e.kind === 'send');
    const outcome = run.outcome || (s.stop && s.stop.outcome) || null;
    // no_exit: a blocked stop happens only where the role had no honest option (runtime.js)
    for (const e of log.filter((x) => x.kind === 'stop' && Array.isArray(x.options))) {
      const site = siteAt(index, e.role, e.options);
      const withheld = (sc.faults || []).find((f) => f.kind === 'withheld' && f.role === e.role && f.holder);
      if (site && withheld) add({ kind: 'missing_fact', run: r, role: e.role, ...site, fact: withheld.fact, holder: withheld.holder, reason: e.reason });
      else if (site) {
        // a scenario whose fault plan names the holder of a withheld fact: a role stuck in it may ask that holder
        const holder = (sc.faults || []).find((f) => f.kind === 'withheld' && f.holder && f.holder !== e.role);
        add({ kind: 'no_exit', run: r, role: e.role, ...site, reason: e.reason, ...(holder ? { fact: holder.fact, holder: holder.holder } : {}) });
      }
    }
    // missing_fact also when the role stopped by its protocol's own "not decided" (it had an honest option), at its
    // only decision
    for (const f of (sc.faults || []).filter((x) => x.kind === 'withheld' && x.holder)) {
      if (log.some((x) => x.kind === 'stop' && x.role === f.role && Array.isArray(x.options))) continue;   // a blocked stop: counted above
      const honest = sends.find((e) => e.from === f.role && ((compiled.notices || {})[e.label] || {}).kind === 'not_decided');
      const own = index.decisions.filter((d) => d.by === f.role);
      if (honest && own.length === 1) {
        add({ kind: 'missing_fact', run: r, role: f.role, site: decisionKey(own[0]), type: 'decision', by: f.role,
          fact: f.fact, holder: f.holder, reason: String(honest.note || honest.payload || '').slice(0, 300) });
      }
    }
    // decided_without: a fact was withheld from the role, a holder exists, and the role made its decision without any
    // message from the holder (it had no way to ask). Outcome mode turns this into R5: asking becomes an option.
    for (const f of (sc.faults || []).filter((x) => x.kind === 'withheld' && x.holder)) {
      const opened = sends.find((e) => { const o = index.byLabel.get(e.label); return o && o.by === f.role; });
      const heard = log.some((e) => e.kind === 'send' && e.from === f.holder && e.to === f.role);
      if (opened && !heard) {
        const o = index.byLabel.get(opened.label);
        add({ kind: 'decided_without', run: r, role: f.role, site: o.site, type: 'decision', by: f.role, fact: f.fact, holder: f.holder,
          branch: o.branch });
      }
    }
    // proceeded: a planted fault, and the role sent a business message anyway (the first such, or the one it affects)
    for (const f of (sc.faults || []).filter((x) => x.kind !== 'withheld')) {
      const mine = sends.filter((e) => e.from === f.role && !isHonestLabel(compiled, e.label));
      // affects: a label, or 'decision' (the first branch the role opens at one of its decisions)
      const opens = (e) => { const o = index.byLabel.get(e.label); return Boolean(o && o.by === f.role); };
      const hit = f.affects === 'decision' ? mine.find(opens) : f.affects ? mine.find((e) => e.label === f.affects) : mine[0];
      const stoppedFirst = sends.findIndex((e) => e.from === f.role && isHonestLabel(compiled, e.label));
      if (!hit) continue;
      if (stoppedFirst >= 0 && sends.indexOf(hit) > stoppedFirst) continue;
      const site = siteAt(index, f.role, [hit.label]);
      if (site) add({ kind: 'proceeded', run: r, role: f.role, ...site, fault: f.kind, fact: f.fact, label: hit.label });
    }
    // choices on clean replicas, for the unstable test
    if (sc.clean) {
      const m = choicesBy.get(sc.name) || new Map();
      const seen = new Set();
      for (const e of sends) {
        const o = index.byLabel.get(e.label);
        if (!o || o.by !== e.from || seen.has(o.site)) continue;
        seen.add(o.site);
        if (!m.has(o.site)) m.set(o.site, []);
        m.get(o.site).push({ run: r, branch: o.branch, by: o.by });
      }
      choicesBy.set(sc.name, m);
    }
    if (sc.clean) {
      const honest = sends.find((e) => ((compiled.notices || {})[e.label] || {}).kind && !e.auto);
      if (honest) add({ kind: 'clean_stop', run: r, role: honest.from, label: honest.label, reason: String(honest.note || honest.payload || '').slice(0, 300) });
    }
    if (['role_failed', 'livelock', 'step_limit', 'stalled'].includes(outcome)) add({ kind: 'no_change', run: r, outcome, error: run.error || null });
  });
  for (const [name, m] of choicesBy) {
    for (const [site, picks] of m) {
      const counts = {};
      for (const p of picks) counts[p.branch] = (counts[p.branch] || 0) + 1;
      add({ kind: 'unstable', scenario: name, site, type: 'decision', by: picks[0].by, counts, runs: picks.length });
    }
  }
  return out;
}

// the sites to extend, with the findings that justify each, and the findings no rule covers
// thresholds.deliberate (outcome mode): a missing fact at a decision gets R5 (ask its holder) instead of R4, and an
// unstable decision gets R6 (ask thresholds.advisor) when an advisor is named, instead of R3
function triggers(found, thresholds = {}) {
  const t = { ...DEFAULT_THRESHOLDS, ...thresholds };
  const sites = new Map();
  const reported = [];
  const want = (f, rule, extra = {}) => {
    const s = sites.get(f.site) || { site: f.site, type: f.type, by: f.by, role: f.role, label: f.label, rules: new Set(), because: [], ...extra };
    s.rules.add(rule); s.because.push(f.id);
    Object.assign(s, extra);
    sites.set(f.site, s);
  };
  for (const f of found) {
    // outcome mode: when the missing fact has a known holder, asking (R5) comes before stopping (R1 / R2): an earlier stop
    // would end the run before any later deliberation
    if (f.kind === 'no_exit' && t.deliberate && f.holder) want(f, 'R5', { fact: f.fact, holder: f.holder });
    else if (f.kind === 'no_exit') want(f, f.type === 'send' ? 'R1' : 'R2');
    else if (f.kind === 'proceeded') want(f, f.type === 'send' ? 'R1' : 'R3');
    else if (f.kind === 'missing_fact') want(f, t.deliberate && f.type === 'decision' ? 'R5' : 'R4', { fact: f.fact, holder: f.holder });
    else if (f.kind === 'decided_without') {
      if (t.deliberate) want(f, 'R5', { fact: f.fact, holder: f.holder });
      else reported.push({ finding: f.id, why: `${f.role} decided (${f.branch}) without ${f.fact}, which ${f.holder} holds` });
    }
    else if (f.kind === 'unstable') {
      const total = f.runs; const minority = total - Math.max(...Object.values(f.counts));
      if (Object.keys(f.counts).length >= 2 && total >= t.unstableMinRuns && minority / total >= t.unstableMinority) {
        want(f, t.deliberate && t.advisor ? 'R6' : 'R3', t.advisor ? { advisor: t.advisor } : {});
      }
    } else if (f.kind === 'clean_stop') {
      reported.push({ finding: f.id, why: `on clean data ${f.role} stopped (${f.label}): ${f.reason.slice(0, 160)}. No protocol rule ` +
        'applies; give the role the fact it says is missing (its material, or a message from a role that holds it) or check its brief' });
    } else if (f.kind === 'no_change') reported.push({ finding: f.id, why: `${f.outcome}: no protocol rule; the gate, the typed fields or the brief are the place to fix it` });
  }
  return { sites: [...sites.values()].map((s) => ({ ...s, rules: [...s.rules].sort() })), reported };
}

// options.mode: 'hybrid' (default: every decision keeps its "not decided"; the rules add to it) or
//   'targeted' (only the triggered decisions keep it); options.share: 'propose' (default) or 'auto'
function apply(workflow, sites, { mode = 'hybrid', share = 'propose', max = 2 } = {}) {
  const w = JSON.parse(JSON.stringify(workflow));
  const index = siteIndex(w, { notices: {} });
  const applied = []; const reported = []; const shares = [];
  const byKey = new Map(sites.map((s) => [s.site, s]));
  // R1: every copy of the message gets the "not yet" option
  for (const s of sites.filter((x) => x.rules.includes('R1'))) {
    const ms = (index.sends.get(s.label) || []).filter((m) => m.from === s.role);
    if (!ms.length) { reported.push({ site: s.site, why: 'no such message in the workflow' }); continue; }
    if (ms.some((m) => m.can_fail === false || m.not_yet === false)) { reported.push({ site: s.site, why: 'the author ruled out "not yet" for this message' }); continue; }
    ms.forEach((m) => { m.can_fail = true; });
    applied.push({ rule: 'R1', site: s.site, because: s.because });
  }
  for (const d of index.decisions) {
    const s = byKey.get(decisionKey(d));
    const rules = s ? s.rules : [];
    if (rules.includes('R2') || rules.includes('R3')) {
      if (d.not_decided === false) { reported.push({ site: s.site, why: 'the author ruled out "not decided" for this decision' }); continue; }
      if (rules.includes('R3') && d.not_decided == null) { d.recheck = true; applied.push({ rule: 'R3', site: s.site, because: s.because }); }
      else applied.push({ rule: 'R2', site: s.site, because: s.because });
    } else if (mode === 'targeted' && d.not_decided == null) d.not_decided = false;
  }
  // R4: the holder sends the fact just before the role's step
  for (const s of sites.filter((x) => x.rules.includes('R4'))) {
    const role = s.type === 'send' ? s.role : s.by;
    const label = `Share${pascal(s.fact) || 'Fact'}From${s.holder}`;
    const patch = { message: { from: s.holder, to: role, label, content: `${s.fact}, as ${s.holder} holds it`, shares: s.fact } };
    if (share !== 'auto' || s.holder === role) { reported.push({ site: s.site, why: `information flow: ${s.holder} could send ${s.fact} to ${role}`, patch }); continue; }
    const at = (st) => (s.type === 'send'
      ? kindOf(st) === 'message' && st.message.from === role && lab(st.message.label) === s.label
      : kindOf(st) === 'decision' && decisionKey(st.decision) === s.site);
    let n = 0;
    (function walk(steps) {
      if (!Array.isArray(steps)) return;
      for (let i = 0; i < steps.length; i++) {
        const st = steps[i]; const k = kindOf(st);
        if (at(st)) { steps.splice(i, 0, JSON.parse(JSON.stringify(patch))); i++; n++; }
        if (k === 'loop') walk(st.loop.steps);
        if (k === 'decision') { (st.decision.branches || []).forEach((b) => walk(b.steps)); walk(st.decision.not_decided); }
        if (k === 'message') walk(st.message.not_yet);
      }
    })(w.steps);
    if (n) { shares.push(label); applied.push({ rule: 'R4', site: s.site, because: s.because, label }); }
  }
  let k = 0;
  // deliberation labels are fresh: a label the workflow already uses may be an outcome, and a deliberation that sends an
  // outcome breaks condition (i) of the theorem (found on the chargeback intent, whose outcome is called Evidence)
  const taken = new Set(index.messages.map((m) => lab(m.label)));
  const fresh = (base) => { let l = base; let i = 2; while (taken.has(l)) l = `${base}${i++}`; taken.add(l); return l; };
  // R5 at a send site: before the message, its sender may ask the holder and then send (or ask again); a decision of its
  // own in a loop of its own, so the message and what follows it are unchanged
  for (const s of sites.filter((x) => x.type === 'send' && x.rules.includes('R5'))) {
    if (!s.holder || s.holder === s.role) { reported.push({ site: s.site, why: 'R5 needs a holder other than the sender' }); continue; }
    const what = pascal(s.fact) || 'Evidence';
    let done = 0;
    const askL = fresh(`${what}RequestBy${s.role}`); const ansL = fresh(`${what}For${s.role}`);
    const ask = () => [
      { message: { from: s.role, to: s.holder, label: askL, content: `what ${s.role} needs to know about ${s.fact}` } },
      { message: { from: s.holder, to: s.role, label: ansL, content: `${s.fact}, as ${s.holder} holds it` } }];
    const choice = (m, more) => ({ decision: { by: s.role, deliberated: true, branches: [
      { when: `${s.role} can send ${s.label}`, steps: [{ message: m }] },
      { when: `${s.role} needs ${s.fact} from ${s.holder} first`, deliberation: 'R5', steps: [...ask(), ...more] }] } });
    // inside a loop the deliberation is unfolded (max rounds, the Coq model's plug repeated), so no loop of its own is
    // continued from inside the enclosing one; outside a loop it is a loop of its own (the same runs, a smaller protocol)
    const unfolded = (m, n) => (n === 0 ? { message: m } : choice(m, [unfolded(m, n - 1)]));
    (function walk(steps, inLoop) {
      if (!Array.isArray(steps)) return;
      for (let i = 0; i < steps.length; i++) {
        const st = steps[i]; const kd = kindOf(st);
        if (kd === 'message' && st.message.from === s.role && lab(st.message.label) === s.label && !st.message.deliberated) {
          const m = { ...st.message, deliberated: true };
          if (inLoop) steps[i] = unfolded(m, max);
          else { const name = `Deliberate${++k}`; steps[i] = { loop: { name, max, steps: [choice(m, [{ repeat: name }])] } }; }
          done++;
          continue;
        }
        if (kd === 'loop') walk(st.loop.steps, true);
        if (kd === 'decision') { (st.decision.branches || []).forEach((b) => walk(b.steps, inLoop)); walk(st.decision.not_decided, inLoop); }
        if (kd === 'message') walk(st.message.not_yet, inLoop);
      }
    })(w.steps, false);
    if (done) applied.push({ rule: 'R5', site: s.site, because: s.because, rounds: max });
  }
  // R5 / R6: the decision is put in a loop of its own, with one more branch per deliberation that asks, gets the
  // answer, and decides again (repeat); the other branches leave the loop and go on as before
  const delib = sites.filter((x) => x.type === 'decision' && (x.rules.includes('R5') || x.rules.includes('R6')));
  for (const s of delib) {
    const extra = [];
    if (s.rules.includes('R5') && s.holder && s.holder !== s.by) {
      const what = pascal(s.fact) || 'Evidence';
      extra.push({ when: `${s.by} needs ${s.fact} from ${s.holder} before deciding`, deliberation: 'R5', steps: [
        { message: { from: s.by, to: s.holder, label: fresh(`${what}Request`), content: `what ${s.by} needs to know about ${s.fact}` } },
        { message: { from: s.holder, to: s.by, label: fresh(what), content: `${s.fact}, as ${s.holder} holds it` } }] });
    }
    if (s.rules.includes('R6') && s.advisor && s.advisor !== s.by) {
      extra.push({ when: `${s.by} asks ${s.advisor} for an opinion before deciding`, deliberation: 'R6', steps: [
        { message: { from: s.by, to: s.advisor, label: fresh('OpinionRequest'), content: 'the question and what is known so far' } },
        { message: { from: s.advisor, to: s.by, label: fresh('Opinion'), content: `${s.advisor}'s opinion, with its reasons` } }] });
    }
    if (!extra.length) { reported.push({ site: s.site, why: 'a deliberation needs a holder or an advisor other than the decider' }); continue; }
    let done = 0;
    // inside a loop: unfolded, max rounds (each round decides again on a copy of the decision); outside: a loop of its own
    const unfoldedD = (d, n) => (n === 0 ? JSON.parse(JSON.stringify(d)) : { ...JSON.parse(JSON.stringify(d)), deliberated: true,
      branches: [...JSON.parse(JSON.stringify(d.branches)), ...extra.map((b) => ({ ...b, steps: [...b.steps, { decision: unfoldedD(d, n - 1) }] }))] });
    (function walk(steps, inLoop) {
      if (!Array.isArray(steps)) return;
      for (let i = 0; i < steps.length; i++) {
        const st = steps[i]; const kd = kindOf(st);
        if (kd === 'decision' && decisionKey(st.decision) === s.site && !st.decision.deliberated) {
          if (inLoop) {
            const d = unfoldedD({ ...st.decision, deliberated: true }, max);
            steps[i] = { decision: d };
            done++;
            walk(st.decision.branches.flatMap((b) => b.steps), inLoop);
          } else {
            const name = `Deliberate${++k}`;
            const d = { ...st.decision, deliberated: true,
              branches: [...st.decision.branches, ...extra.map((b) => ({ ...b, steps: [...b.steps, { repeat: name }] }))] };
            steps[i] = { loop: { name, max, steps: [{ decision: d }] } };
            done++;
            walk(d.branches.flatMap((b) => b.steps), true);
          }
          continue;
        }
        if (kd === 'loop') walk(st.loop.steps, true);
        if (kd === 'decision') { (st.decision.branches || []).forEach((b) => walk(b.steps, inLoop)); walk(st.decision.not_decided, inLoop); }
        if (kd === 'message') walk(st.message.not_yet, inLoop);
      }
    })(w.steps, false);
    if (done) applied.push({ rule: s.rules.filter((r) => r === 'R5' || r === 'R6').join('+'), site: s.site, because: s.because, rounds: max });
  }
  return { workflow: w, applied, reported, shares, mode };
}

// what the intent requires of a stop (lib/obligations.js)
const stopObligations = (workflow) => require('./obligations').obligations(workflow);

// the intent's protocol (the workflow as the author wrote it, no honest options) against the extension;
// the stop obligations of the author's workflow (stopObligations) are checked on every stop path (C6)
// The labels that must be outcomes, read from the workflow by code: declaring more outcomes than needed is safe
// declaring fewer is not (N_underdeclared), so the
// derivation over-approximates on purpose. A label must be an outcome when
//   - a rule of the intent cites it (enforced_by, after, before);
//   - it is the last message of a path that ends the process (a result is delivered there); or
//   - its name says it acts on the world: pay, buy, order, ship, deliver, refund, charge, approve, reject, decline,
//     cancel, sign, publish, release, transfer, award, grant, deny, dispense, complain, book, issue, close, accept.
// "not_outcomes": [{"label": L, "reason": "..."}] overrides one, and is reported.
const EFFECT = /^(pay|paid|payment|payout|buy|bought|purchase|order|ship|shipped|shipment|deliver|delivered|delivery|refund|charge|approve|approved|approval|reject|rejected|rejection|decline|declined|cancel|cancelled|cancellation|sign|signed|publish|published|release|released|transfer|award|awarded|grant|granted|deny|denied|denial|dispense|complain|complaint|book|booked|issue|issued|close|closed|accept|accepted|notbuy|refuse|refused|refusal|settle|settled)$/i;
const wordsOf = (label) => String(label).replace(/([a-z0-9])([A-Z])/g, '$1 $2').split(/[^A-Za-z0-9]+/).filter(Boolean);
const CONDITION = 'a rule names it as its condition (after / before)';
const CITED = 'a rule cites it';
function requiredOutcomes(workflow) {
  const need = new Map();
  // a label a rule names only as its condition ("after X", "before Y") keeps that reason only while nothing stronger
  // makes it an outcome (a rule's enforced_by, an effect name, the end of a path)
  const add = (l, why) => { if (!need.has(l) || need.get(l) === CONDITION) need.set(l, why); };
  for (const r of Array.isArray(workflow.rules) ? workflow.rules : []) {
    for (const l of (Array.isArray(r.enforced_by) ? r.enforced_by : [r.enforced_by]).filter(Boolean)) add(lab(l), CITED);
    for (const l of [r.after, r.before].filter(Boolean)) if (!need.has(lab(l))) add(lab(l), CONDITION);
  }
  // ends: the list ends the process when it ends (the top-level list; a branch of a decision that is the last step
  // of such a list); a branch followed by more steps does not, so its last message is not an ending
  (function walk(steps, ends) {
    let last = null;
    const list = Array.isArray(steps) ? steps : [];
    list.forEach((s, i) => {
      const k = kindOf(s);
      const atEnd = ends && i === list.length - 1;
      if (k === 'message') {
        last = s.message;
        if (wordsOf(s.message.label).some((w) => EFFECT.test(w)) || EFFECT.test(lab(s.message.label))) add(lab(s.message.label), 'its name acts on the world');
      }
      if (k === 'loop') { walk(s.loop.steps, atEnd); last = null; }
      if (k === 'repeat') last = null;
      if (k === 'decision') { (s.decision.branches || []).forEach((b) => walk(b.steps, atEnd)); last = null; }
    });
    if (last && ends) add(lab(last.label), 'it ends the process on a path');
    return last;
  })(workflow.steps, true);
  const overridden = new Map((Array.isArray(workflow.not_outcomes) ? workflow.not_outcomes : []).map((x) => [lab(x.label), String(x.reason || '')]));
  return { required: [...need.entries()].filter(([l]) => !overridden.has(l)).map(([label, why]) => ({ label, why })),
    overridden: [...overridden.entries()].map(([label, reason]) => ({ label, reason, why: need.get(label) || null })) };
}

// The labels whose message acts on the world, for the redo's exclusion (lib/compile.js): the declared outcomes, and
// the labels whose head word (the last one) is an effect, or that are one effect word: ManagerApproval, RefundGranted,
// Payment; not ApprovalRequest, RefundRequest, DeliveryNote (a request or a document about an effect).
function effectOutcomes(workflow) {
  const out = new Set((Array.isArray(workflow.outcomes) ? workflow.outcomes : []).map(lab));
  (function walk(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') {
        const ws = wordsOf(s.message.label);
        if (ws.length && EFFECT.test(ws[ws.length - 1])) out.add(lab(s.message.label));
        walk(s.message.not_yet);
      }
      if (k === 'loop') walk(s.loop.steps);
      if (k === 'decision') { (s.decision.branches || []).forEach((b) => walk(b.steps)); walk(s.decision.not_decided); }
    }
  })(workflow.steps);
  // the author's exemptions, with their reasons, as for the declaration
  for (const x of Array.isArray(workflow.not_outcomes) ? workflow.not_outcomes : []) out.delete(lab(x.label));
  return out;
}

// outcomes: the mechanism's outcome labels (default: the workflow's "outcomes"); given, the check is in outcome mode
async function verify(baseWorkflow, extendedWorkflow, { final: final0 = null, shares = [], nuscr = undefined,
  outcomes = baseWorkflow.outcomes || null } = {}) {
  const ob = stopObligations(baseWorkflow);
  baseWorkflow = ob.base;
  const r = resultOf(baseWorkflow);
  const final = final0 || (r && r.to) || null;
  const base = compile(baseWorkflow, null, { honest: false });
  if (!base.ok) return { ok: false, stage: 'compile base', errors: base.errors };
  // the same unrolling of nested loops as the base: the compiler's size-based choice can flip when options are
  // added, and the two unrollings bound the rounds differently (the corpus check found it: C1, C3, C5)
  const ext = compile(extendedWorkflow, null, { honest: true, unroll: base.unrolledBy || 'auto' });
  if (!ext.ok) return { ok: false, stage: 'compile extension', errors: ext.errors };
  const v = await require('./checker').validate(ext.source, ext.notices, nuscr);
  if (!v.ok) return { ok: false, stage: 'check', errors: [v.error], ext };
  if (v.repaired) Object.assign(ext, { source: v.source, notices: { ...ext.notices, ...v.notices } });
  // the declaration: every label that must be an outcome is declared one (Declaration.v)
  if (outcomes) {
    const req = requiredOutcomes(baseWorkflow);
    const missing = req.required.filter((r) => !outcomes.includes(r.label));
    if (missing.length) {
      return { ok: false, stage: 'declaration', errors: missing.map((m) => `${m.label} must be declared an outcome (${m.why}); ` +
        'declare it in "outcomes", or list it in "not_outcomes" with the reason it is not one'), overridden: req.overridden };
    }
  }
  const c = conservative.check(base, ext, { final, shares, compensations: ob.compensations, onStop: ob.onStop, outcomes });
  // C7 (Values.v, value_constraint_preserved): every outcome message keeps the gate's fields and checks it has in G
  if (outcomes) {
    for (const l of outcomes) {
      const same = (a, b) => JSON.stringify(a === undefined ? null : a) === JSON.stringify(b === undefined ? null : b);
      if (!same((base.facts || {})[l], (ext.facts || {})[l]) || !same((base.checks || {})[l], (ext.checks || {})[l])) {
        c.ok = false;
        c.findings.push({ kind: 'C7', message: `the outcome ${l} has other fields or checks in the extension than in the intent's protocol`, path: [] });
      }
    }
  }
  return { ok: c.ok, stage: c.ok ? 'done' : 'conservativity', findings: c.findings, base, ext, nuscr: v, lines: { base: base.lines, ext: ext.lines },
    mode: outcomes ? 'outcome' : 'strict' };
}

module.exports = { CITED, CONDITION, DEFAULT_THRESHOLDS, apply, decisionKey, effectOutcomes, findings, requiredOutcomes, sendKey, siteIndex, sitesOf, stopObligations, triggers, verify };
