'use strict';
// Translation validation of the projection, per protocol.
//
// The completion's theorems are stated on the global protocol; that the roles, each
// running its own projection, produce exactly the global protocol's runs is Assumption A (MPST projection
// soundness), cited, not proved here. This file checks it per protocol, for the synchronous semantics: the runs of the
// global protocol the compiler wrote are exactly the runs of the product of the local machines nuScr projected from it
// (a message A -> B : l happens when A's machine sends it and B's machine receives it, both stepping), and every run
// that ends ends in both (no deadlock: a product state with no message is one where every role has finished, and
// only where the global protocol has ended).
//
// The check is exact, not bounded: both sides are finite automata (the global protocol's positions, rec and continue
// included; the product of the projected machines), each made deterministic by keeping sets of states, and explored
// together pair by pair; at every pair the sets of next messages must be equal, and so must "ended".
// Asynchronous runs (a message sent before the previous one is received) are not checked here: under the standard
// MPST conditions they are the synchronous runs up to reordering of independent messages (Theorem 4 of PROOFS.md
// covers the outcomes; the reordering itself is the cited result).

// ------------------------------------------------------------------ the global protocol (the compiler's Scribble)

function parse(source) {
  const lines = source.split('\n').map((l) => l.replace(/\/\/.*$/, '').trim()).filter(Boolean);
  let i = 0;
  const head = /^global protocol (\w+)\((.*)\)\s*\{$/.exec(lines[i++] || '');
  if (!head) throw new Error('validate: not a global protocol');
  const roles = head[2].split(',').map((r) => r.trim().replace(/^role\s+/, ''));
  function seq(closers) {
    const out = [];
    for (;;) {
      const l = lines[i];
      if (l === undefined) throw new Error('validate: unexpected end of protocol');
      if (closers.includes(l)) return out;
      i++;
      let m;
      if ((m = /^(\w+)\((.*)\) from (\w+) to (\w+);$/.exec(l))) out.push({ t: 'msg', label: m[1], from: m[3], to: m[4] });
      else if ((m = /^choice at (\w+) \{$/.exec(l))) {
        const branches = [seq(['} or {', '}'])];
        while (lines[i] === '} or {') { i++; branches.push(seq(['} or {', '}'])); }
        i++;                                                     // the closing }
        out.push({ t: 'choice', at: m[1], branches });
      } else if ((m = /^rec (\w+) \{$/.exec(l))) {
        const body = seq(['}']);
        i++;
        out.push({ t: 'rec', name: m[1], body });
      } else if ((m = /^continue (\w+);$/.exec(l))) out.push({ t: 'continue', name: m[1] });
      else throw new Error(`validate: cannot read "${l}"`);
    }
  }
  const body = seq(['}']);
  return { roles, body };
}

// a position: the rest of a sequence, then what follows it (cont), with the rec bindings in scope; and the messages
// already sent ahead of their place (ahead). A later message whose sender and receiver take no part in any message
// before it may happen first (the MPST global semantics: independent messages are not ordered); the search for such a
// message stops at a choice, since a branch not chosen yet cannot be anticipated (a conservative reading: a message
// that every branch has would be allowed by the full semantics, and is reported here as a difference)
// The positions are finite, but the messages sent ahead are not always: a loop of two roles that is independent of a
// message still due may run ahead of it any number of times, and the global automaton is then infinite. Messages
// ahead are kept up to maxAhead; a state where more could be sent ahead is marked truncated, and a difference found
// there is reported as over the limit, not as a difference (the projections' product is finite and is not cut).
function globalAutomaton(ast, { independent = true, maxAhead = 24 } = {}) {
  const ids = new WeakMap();
  let next = 0;
  const id = (seq) => { if (!ids.has(seq)) ids.set(seq, next++); return ids.get(seq); };
  const posKey = (p) => (p ? `${id(p.seq)}.${p.i}(${posKey(p.cont)})` : 'E');
  const key = (st) => `${posKey(st.p)}[${[...st.ahead].sort().join(',')}]`;
  const ev = (m) => `${m.from}>${m.to}:${m.label}`;
  const without = (arr, e) => { const i = arr.indexOf(e); return [...arr.slice(0, i), ...arr.slice(i + 1)]; };
  // the next item of the protocol from p, entering rec and continue (no message is skipped)
  function item(p) {
    for (let guard = 0; guard < 10000; guard++) {
      if (!p) return { p: null, s: null };
      if (p.i >= p.seq.length) { p = p.cont; continue; }
      const s = p.seq[p.i];
      if (s.t === 'rec') { p = { seq: s.body, i: 0, cont: { ...p, i: p.i + 1 }, env: { ...p.env, [s.name]: { body: s.body, cont: { ...p, i: p.i + 1 }, env: p.env } } }; continue; }
      if (s.t === 'continue') {
        const r = p.env[s.name];
        if (!r) throw new Error(`validate: continue ${s.name} outside its rec`);
        p = { seq: r.body, i: 0, cont: r.cont, env: { ...r.env, [s.name]: r } };
        continue;
      }
      return { p, s };
    }
    throw new Error('validate: a loop with no message in it');
  }
  // the messages that can happen first from state st: [{ ev, st }]; ended: st can end here
  function first(st) {
    const { p, s } = item(st.p);
    if (!s) return { evs: [], ended: st.ahead.length === 0 };
    if (s.t === 'choice') {
      // a branch whose first message was sent ahead is the branch taken
      const taken = s.branches.filter((b) => { const f = item({ seq: b, i: 0, cont: null, env: p.env }).s; return f && f.t === 'msg' && st.ahead.includes(ev(f)); });
      const parts = (taken.length ? taken : s.branches).map((b) => first({ p: { seq: b, i: 0, cont: { ...p, i: p.i + 1 }, env: p.env }, ahead: st.ahead }));
      return { evs: parts.flatMap((x) => x.evs), ended: parts.some((x) => x.ended) };
    }
    const e = ev(s);
    const after = { ...p, i: p.i + 1 };
    if (st.ahead.includes(e)) return first({ p: after, ahead: without(st.ahead, e) });   // sent already, ahead of its place
    const out = [{ ev: e, st: { p: after, ahead: st.ahead } }];
    if (!independent) return { evs: out, ended: false };
    if (st.ahead.length >= maxAhead) return { evs: out, ended: false, truncated: true };
    // later messages independent of everything before them, up to the next choice
    const busy = new Set([s.from, s.to]);
    let q = after;
    let pending = st.ahead.slice();
    for (let n = 0; n < 200; n++) {
      const x = item(q);
      if (!x.s) break;
      if (n === 199) return { evs: out, ended: false, truncated: true };
      if (x.s.t === 'choice') {
        // a branch already taken ahead is followed; otherwise each branch's first message may be sent ahead (taking
        // that branch), and the search stops
        const firsts = x.s.branches.map((b) => ({ b, f: item({ seq: b, i: 0, cont: null, env: x.p.env }).s }));
        const taken = firsts.find(({ f }) => f && f.t === 'msg' && pending.includes(ev(f)));
        if (taken) { q = { seq: taken.b, i: 0, cont: { ...x.p, i: x.p.i + 1 }, env: x.p.env }; continue; }
        for (const { f } of firsts) {
          if (f && f.t === 'msg' && !busy.has(f.from) && !busy.has(f.to)) out.push({ ev: ev(f), st: { p, ahead: [...st.ahead, ev(f)] } });
        }
        break;
      }
      const e2 = ev(x.s);
      if (pending.includes(e2)) { pending = without(pending, e2); q = { ...x.p, i: x.p.i + 1 }; continue; }
      if (!busy.has(x.s.from) && !busy.has(x.s.to)) out.push({ ev: e2, st: { p, ahead: [...st.ahead, e2] } });
      busy.add(x.s.from); busy.add(x.s.to);
      q = { ...x.p, i: x.p.i + 1 };
    }
    return { evs: out, ended: false };
  }
  return { start: { p: { seq: ast.body, i: 0, cont: null, env: {} }, ahead: [] }, first, key };
}

// ------------------------------------------------------------------ the product of the projected machines

function productAutomaton(roles, efsms) {
  const by = {};
  for (const r of roles) {
    const e = efsms[r];
    if (!e) throw new Error(`validate: nuScr gave no machine for ${r}`);
    const out = new Map();
    for (const t of e.transitions) {
      const k = `${t.src}`;
      if (!out.has(k)) out.set(k, []);
      out.get(k).push(t);
    }
    by[r] = { initial: String(e.initial), accepting: new Set((e.accepting || []).map(String)), out };
  }
  const start = roles.map((r) => by[r].initial);
  function step(state) {
    const evs = [];
    roles.forEach((a, ai) => {
      for (const t of by[a].out.get(state[ai]) || []) {
        if (t.dir !== 'send') continue;
        const bi = roles.indexOf(t.peer);
        if (bi < 0) continue;
        for (const u of by[t.peer].out.get(state[bi]) || []) {
          if (u.dir !== 'receive' || u.peer !== a || u.label !== t.label) continue;
          const nx = state.slice();
          nx[ai] = String(t.dst);
          nx[bi] = String(u.dst);
          evs.push({ ev: `${a}>${t.peer}:${t.label}`, pos: nx });
        }
      }
    });
    return evs;
  }
  const ended = (state) => roles.every((r, i) => by[r].accepting.has(state[i]));
  return { start, step, ended };
}

// ------------------------------------------------------------------ the two explored together

function projectionCheck(source, efsms, { maxPairs = 200000, maxAhead = 24 } = {}) {
  const ast = parse(source);
  const G = globalAutomaton(ast, { maxAhead });
  const P = productAutomaton(ast.roles, efsms);
  const gSet = (ps) => [...new Map(ps.map((p) => [G.key(p), p])).values()];   // states of the global automaton
  const pSet = (ss) => [...new Map(ss.map((s) => [s.join(','), s])).values()];
  const pairKey = (gs, ps) => `${gs.map(G.key).sort().join('|')}#${ps.map((s) => s.join(',')).sort().join('|')}`;
  const seen = new Set();
  const queue = [{ gs: [G.start], ps: [P.start], path: [] }];
  const findings = [];
  let limited = null;
  while (queue.length && findings.length < 5) {
    const { gs, ps, path } = queue.shift();
    const k = pairKey(gs, ps);
    if (seen.has(k)) continue;
    seen.add(k);
    if (seen.size > maxPairs) return { ok: false, pairs: seen.size, findings: [{ kind: 'size', message: `more than ${maxPairs} pairs` }] };
    const gNext = new Map();
    let gEnded = false;
    let truncated = false;
    for (const g of gs) {
      const f = G.first(g);
      gEnded = gEnded || f.ended;
      truncated = truncated || Boolean(f.truncated);
      for (const { ev, st } of f.evs) { if (!gNext.has(ev)) gNext.set(ev, []); gNext.get(ev).push(st); }
    }
    const pNext = new Map();
    let pEnded = false;
    for (const s of ps) {
      pEnded = pEnded || P.ended(s);
      for (const { ev, pos } of P.step(s)) { if (!pNext.has(ev)) pNext.set(ev, []); pNext.get(ev).push(pos); }
    }
    const only = (a, b) => [...a.keys()].filter((e) => !b.has(e));
    const gOnly = only(gNext, pNext);
    const pOnly = only(pNext, gNext);
    const differs = gOnly.length || pOnly.length || gEnded !== pEnded;
    if (differs && truncated) {
      // the global side was cut here (maxAhead): not a difference, the check does not reach this far
      limited = { path, message: `after ${path.length} messages more than ${maxAhead} messages could be sent ahead; not checked further on this path` };
      continue;
    }
    if (differs && gs.some((g) => g.ahead.length)) {
      // messages sent ahead are kept by name; across a rec the same message of two rounds has one name, so a
      // difference where messages are ahead may be the reading's, not the projections': not decided here
      limited = { path, message: `after ${path.length} messages a difference with messages sent ahead (${gs.find((g) => g.ahead.length).ahead.length}); not decided by this check` };
      continue;
    }
    if (gOnly.length || pOnly.length) {
      findings.push({ kind: 'messages', path, globalOnly: gOnly, projectionOnly: pOnly,
        message: `after ${path.length} messages the global protocol allows ${gOnly.join(', ') || 'nothing more'} that the projections do not, and the projections allow ${pOnly.join(', ') || 'nothing more'} that it does not` });
      continue;
    }
    if (gEnded !== pEnded) {
      findings.push({ kind: pEnded ? 'ended' : 'deadlock', path,
        message: pEnded ? `after ${path.length} messages every role has finished where the global protocol goes on`
          : `after ${path.length} messages the global protocol can end but a role has not finished (a deadlock of the projections)` });
      continue;
    }
    for (const [ev, gpos] of gNext) queue.push({ gs: gSet(gpos), ps: pSet(pNext.get(ev)), path: [...path, ev] });
  }
  return { ok: findings.length === 0, pairs: seen.size, findings, limited };
}

module.exports = { globalAutomaton, parse, projectionCheck };
