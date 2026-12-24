'use strict';
// Translation validation of the completion, per protocol: the runs of
// a compiled protocol, as the runtime lets them through, are runs of comp K,
// and the runs comp K has are there.
//
// comp K gives a judgement by r its honest branch: when rounds are left on this path and the last message r received
// (from f, label l) is no outcome, r asks f for l again (Ask), f restates it (Again), and r faces the same judgement
// with one round less; otherwise the honest stop. The compiled protocol writes this with notices, relays and copies (or
// a loop), and the runtime opens a redo only to the sender its ledger shows and closes the fallback stop while a redo
// fits (lib/runtime.js redoClosed, closedFor). Every run of the compiled protocol is explored, with what the run has
// done so far: the last message each role received, the rounds used on the path, and the step a redo expects next.
//
// At each site where a role has honest options, against comp K:
//   unsound      a run comp K does not have: a redo offered beyond the rounds, of an outcome, or with the wrong round;
//                a redo request to someone else than the redo named, no restatement of the message asked for, a return
//                to another decision, or a plain stop left open beside an open redo
//   incomplete   a redo comp K makes that the compiled protocol replaces by a stop (the sender the run shows was not
//                compiled as a feeder): a stop where comp K would ask again; sound, but less than comp K
// A site whose honest options are a stop only (a routing decision, a decision that repeats a loop, the plain
// mode) is counted, not compared: the compiler's policy there is the stop.
// Branch notices, relays and the interim result are erased (they are not outcomes).

const { globalAutomaton, parse } = require('./validate');

function instanceCheck(compiled, { outcomes = new Set(), K = Number.isInteger(compiled.redo) ? compiled.redo : 0, maxStates = 300000 } = {}) {
  const notices = compiled.notices || {};
  const relays = compiled.relays || {};
  const stopMarks = compiled.stopMarks || {};
  const restatements = compiled.restatements || {};
  const loop = compiled.redoEncoding === 'loop';
  const G = globalAutomaton(parse(compiled.source), { independent: false });
  const evOf = (e) => { const m = /^(\w+)>(\w+):(\w+)$/.exec(e); return { from: m[1], to: m[2], label: m[3] }; };
  const isBusiness = (l) => !notices[l] && !relays[l] && !stopMarks[l];
  const decisionOf = (labels) => labels.filter((l) => notices[l] && !notices[l].kind).map((l) => notices[l].when).sort().join(' | ');
  const findings = { unsound: [], incomplete: [] };
  const count = { states: 0, sites: 0, redoSites: 0, stopOnly: 0, redos: 0 };
  const add = (kind, path, message) => { if (findings[kind].length < 5) findings[kind].push({ path: process.env.STJP_INSTANCE_FULL_PATH ? path : path.slice(-40), message }); };
  const seen = new Set();
  // the runtime's bounds (lib/bounds.js exhausted): a bounded label is closed once its group has sent its budget
  const bounds = compiled.bounds || {};
  const groupOf = (l) => [...((compiled.boundGroups || {})[l] || [l])].sort().join(',');
  const exhausted = (used, l) => bounds[l] > 0 && (used[groupOf(l)] || 0) >= bounds[l];
  const stack = [{ st: G.start, ctx: {}, rounds: 0, used: {}, expect: null, path: [] }];
  while (stack.length) {
    const cur = stack.pop();
    const key = `${G.key(cur.st)}#${JSON.stringify(cur.ctx)}#${cur.rounds}#${JSON.stringify(cur.used)}#${JSON.stringify(cur.expect)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    if (++count.states > maxStates) return { ok: false, count, findings: { ...findings, unsound: [...findings.unsound, { message: `more than ${maxStates} states` }] } };
    const f = G.first(cur.st);
    let evs = f.evs.map((x) => ({ ...x, ...evOf(x.ev) })).filter((x) => !exhausted(cur.used, x.label));
    // the decision a role faces is its options still open: a branch whose bound is spent (a workflow loop's last
    // round) is gone both where the redo is asked and where the role returns, so the two are compared alike
    const openHere = evs;
    // after the restatement, the role that redid faces the same decision again
    let expectHere = cur.expect;
    if (expectHere && expectHere.kind === 'reenter' && evs.some((x) => x.from === expectHere.r && notices[x.label])) {
      const dec = decisionOf(evs.filter((x) => x.from === expectHere.r).map((x) => x.label));
      if (dec !== expectHere.dec) add('unsound', cur.path, `${expectHere.r} returns to another decision (${dec}) than the one it redid (${expectHere.dec})`);
      expectHere = null;
    }
    // a site: a role with honest options among its next messages
    const honest = evs.filter((x) => notices[x.label] && notices[x.label].kind && notices[x.label].by === x.from);
    // a site is a choice: two or more branches of the role (the notices of a branch already chosen, to the next roles,
    // are its copies, one branch)
    const branchesHere = new Set(evs.filter((x) => notices[x.label] && honest.length && x.from === honest[0].from).map((x) => notices[x.label].branch || x.label));
    if (honest.length && branchesHere.size >= 2) {
      count.sites++;
      const r = honest[0].from;
      const c = cur.ctx[r];
      const left = K - cur.rounds;
      const redo = honest.filter((x) => notices[x.label].redo);
      const stops = honest.filter((x) => !notices[x.label].redo);
      if (!redo.length) {
        count.stopOnly++;
      } else {
        count.redoSites++;
        const fits = (x) => c && notices[x.label].redo.from === c.from && notices[x.label].redo.label === c.label;
        const match = redo.filter(fits);
        const required = left > 0 && c && !outcomes.has(c.label);
        if (required && !match.length && !redo.some((x) => fits(x))) add('incomplete', cur.path, `${r} would ask ${c.from} for ${c.label} again (${left} rounds left); the compiled protocol offers no such redo here`);
        for (const x of match) if (outcomes.has(c.label)) add('unsound', cur.path, `${r} may ask for the outcome ${c.label} again (${x.label})`);
        // open by the runtime: the sender the ledger shows (redoClosed), its bound not spent (exhausted labels are gone
        // from evs already); a redo the runtime opens with no round left in comp K is reported at its request below
        const open = match;
        if (open.length) {
          for (const x of stops) if (!notices[x.label].fallback) add('unsound', cur.path, `${r}'s plain stop ${x.label} stays open beside the open redo`);
        }
        // the runtime: a redo opens only to the sender the ledger shows; the fallback stop closes while a redo fits
        const allowed = new Set([...(open.length ? open : stops)].map((x) => x.ev));
        evs = evs.filter((x) => !(notices[x.label] && notices[x.label].kind && notices[x.label].by === x.from) || allowed.has(x.ev));
      }
    }
    if (!evs.length && f.ended && expectHere) add('unsound', cur.path, `the run ends while ${expectHere.kind} is expected`);
    for (const x of evs) {
      const n = notices[x.label];
      let { ctx, rounds } = cur;
      let expect = expectHere;
      let bad = null;
      if (n && expect && expect.kind === 'again' && n.kind && n.by === expect.f && n.stop) {
        expect = null;              // restateNotYet (opt-in): the role asked again says it holds nothing more and stops
      } else if (n) {
        // the redo is chosen at the site; its notices to the other roles follow and do not choose again
        if (n.kind && n.by === x.from && n.redo && !(expect && expect.kind === 'ask' && expect.r === x.from)) expect = { kind: 'ask', r: x.from, f: n.redo.from, l: n.redo.label, dec: decisionOf(openHere.filter((y) => y.from === x.from).map((y) => y.label)) };
      } else if (relays[x.label]) {
        if (expect && expect.kind === 'ask') {
          if (x.from !== expect.r || x.to !== expect.f) bad = `the redo request goes ${x.from} -> ${x.to}, the redo named ${expect.r} -> ${expect.f}`;
          else {
            if (rounds >= K) bad = `${expect.r} asks ${expect.f} again with no round left in comp K (${rounds} of ${K} used): the runtime lets it through`;
            rounds += 1; count.redos++; expect = { ...expect, kind: 'again' };
          }
        }
      } else if (!stopMarks[x.label]) {
        if (expect && expect.kind === 'ask') bad = `${x.label} comes where ${expect.r}'s redo request was due`;
        else if (expect && expect.kind === 'again') {
          if (x.from !== expect.f || x.to !== expect.r || restatements[x.label] !== expect.l) bad = `${x.from} -> ${x.to} : ${x.label} comes where ${expect.f}'s restatement of ${expect.l} was due`;
          else expect = { ...expect, kind: 'reenter' };
        } else if (expect && expect.kind === 'reenter') bad = `${x.label} comes between the restatement and ${expect.r}'s decision`;
        ctx = { ...ctx, [x.to]: { from: x.from, label: restatements[x.label] || x.label } };
      }
      if (bad) { add('unsound', [...cur.path, x.ev], bad); continue; }
      const used = bounds[x.label] > 0 ? { ...cur.used, [groupOf(x.label)]: (cur.used[groupOf(x.label)] || 0) + 1 } : cur.used;
      stack.push({ st: x.st, ctx, rounds, used, expect, path: [...cur.path, x.ev] });
    }
  }
  return { ok: !findings.unsound.length && !findings.incomplete.length, sound: !findings.unsound.length, count, findings };
}

module.exports = { instanceCheck };
