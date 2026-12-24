'use strict';
// The meaning of a protocol: the set of its interaction sequences (Chen, PLACES 2014, Def. 5;
// Castagna, Dezani-Ciancaglini & Padovani, LMCS 2012). A sequence is a list of "A>B:Label" events,
// and a sequence that completes the protocol ends with "✓". Every prefix of a run counts too.
// `do` and `call` both run the sub-protocol's body in place (a call is a silent step, rule [CALL]),
// and a message the `erase` function picks is a silent step too (rule [RED]): two protocols that
// differ only by erased messages and by where the sessions are cut have the same meaning.
// Equivalence is decided on the automata (subset construction plus Hopcroft-Karp union-find),
// and a difference comes back as a shortest trace that one side has and the other does not.

const TICK = '✓';

function automaton(mod, protoName, { erase = () => false, maxNodes = 2_000_000 } = {}) {
  const edges = []; // node -> [[label|null, to], ...]
  const node = () => { if (edges.length > maxNodes) throw new Error('automaton too large'); edges.push([]); return edges.length - 1; };
  const FINAL = node();
  const memo = new Map(); // sub-protocol entry nodes are rebuilt per call site (roles differ)
  function blk(block, i, cont, env, subst, stack) {
    if (i >= block.length) return cont;
    const s = block[i];
    const S = (r) => (subst[r] || r);
    switch (s.t) {
      case 'note': return blk(block, i + 1, cont, env, subst, stack);
      case 'stop': return FINAL;
      case 'msg': {
        const rest = blk(block, i + 1, cont, env, subst, stack); const n = node();
        const m = { ...s, from: S(s.from), to: S(s.to) };
        edges[n].push([erase(m) ? null : `${m.from}>${m.to}:${m.label}`, rest]); return n;
      }
      case 'choice': {
        const rest = blk(block, i + 1, cont, env, subst, stack); const n = node();
        for (const b of s.branches) edges[n].push([null, blk(b, 0, rest, env, subst, stack)]);
        return n;
      }
      case 'rec': {
        const rest = blk(block, i + 1, cont, env, subst, stack); const r = node();
        edges[r].push([null, blk(s.body, 0, rest, { ...env, [s.name]: r }, subst, stack)]); return r;
      }
      case 'continue': {
        if (!(s.name in env)) throw new Error(`continue ${s.name} outside its loop`);
        return env[s.name];
      }
      case 'do': case 'call': {
        const P = mod.protocols[s.proto];
        if (!P) throw new Error(`unknown protocol ${s.proto}`);
        if (stack.includes(s.proto)) throw new Error(`recursive call of ${s.proto} is not supported`);
        const rest = blk(block, i + 1, cont, env, subst, stack);
        const sub = {}; P.roles.forEach((r, k) => { sub[r] = S(s.args[k] || r); });
        // the same sub-protocol with the same roles and the same continuation is built once
        const mk = `${s.proto}|${JSON.stringify(sub)}|${rest}`;
        if (memo.has(mk)) return memo.get(mk);
        const n = node(); memo.set(mk, n);
        edges[n].push([null, blk(P.body, 0, rest, {}, sub, [...stack, s.proto])]);
        return n;
      }
      default: throw new Error(`unknown statement ${s.t}`);
    }
  }
  const P = mod.protocols[protoName];
  const start = blk(P.body, 0, FINAL, {}, {}, [protoName]);
  return { edges, start, final: FINAL };
}

function closure(A, set) {
  const out = new Set(set); const st = [...set];
  while (st.length) { const n = st.pop(); for (const [l, t] of A.edges[n]) if (l === null && !out.has(t)) { out.add(t); st.push(t); } }
  return out;
}
// deterministic view: states are ε-closed node sets (as sorted keys); ∅ is the dead state
function dfa(A) {
  const states = new Map(); const keyOf = (s) => [...s].sort((a, b) => a - b).join(',');
  const get = (set) => { const c = closure(A, set); const k = keyOf(c); if (!states.has(k)) states.set(k, { set: c, out: null }); return k; };
  const start = get([A.start]);
  const step = (k) => {
    const st = states.get(k);
    if (!st.out) {
      const by = new Map();
      for (const n of st.set) for (const [l, t] of A.edges[n]) if (l !== null) { if (!by.has(l)) by.set(l, []); by.get(l).push(t); }
      st.out = new Map([...by].map(([l, ts]) => [l, get(ts)]));
      if (st.set.has(A.final)) st.out.set(TICK, '#done');
    }
    return st.out;
  };
  return { start, step, size: () => states.size };
}

// shortest trace in one language and not the other, or null when the languages are equal
function difference(A, B, { limit = 500000 } = {}) {
  const a = dfa(A); const b = dfa(B);
  const parent = new Map(); const find = (x) => { while (parent.get(x) !== x) x = parent.get(x); return x; };
  const union = (x, y) => { for (const z of [x, y]) if (!parent.has(z)) parent.set(z, z); parent.set(find(x), find(y)); };
  const queue = [[a.start, b.start, []]]; union('A' + a.start, 'B' + b.start);
  let seen = 0;
  while (queue.length) {
    const [x, y, path] = queue.shift();
    if (++seen > limit) throw new Error('equivalence check too large');
    const ox = x === '#done' ? new Map() : a.step(x); const oy = y === '#done' ? new Map() : b.step(y);
    for (const l of new Set([...ox.keys(), ...oy.keys()])) {
      if (!ox.has(l) || !oy.has(l)) return { trace: [...path, l], onlyIn: ox.has(l) ? 'first' : 'second' };
      const nx = ox.get(l); const ny = oy.get(l);
      const kx = 'A' + nx; const ky = 'B' + ny;
      if (!parent.has(kx)) parent.set(kx, kx); if (!parent.has(ky)) parent.set(ky, ky);
      if (find(kx) !== find(ky)) { union(kx, ky); queue.push([nx, ny, [...path, l]]); }
    }
  }
  return null;
}

// does the protocol allow this run? (a complete run ends with ✓)
function accepts(A, trace, { complete = true } = {}) {
  const d = dfa(A); let k = d.start;
  for (const l of trace) { if (k === '#done') return false; const o = d.step(k); if (!o.has(l)) return false; k = o.get(l); }
  return complete ? (k === '#done' || d.step(k).has(TICK)) : true;
}

// every complete run up to `max` events (for tests and for counting paths)
function runs(A, { max = 200, cap = 100000 } = {}) {
  const d = dfa(A); const out = []; const st = [[d.start, []]];
  while (st.length && out.length < cap) {
    const [k, path] = st.pop();
    if (path.length > max) continue;
    for (const [l, n] of d.step(k)) { if (l === TICK) out.push(path); else st.push([n, [...path, l]]); }
  }
  return out;
}

module.exports = { automaton, difference, accepts, runs, dfa, TICK };
