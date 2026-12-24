'use strict';
// The conservativity check: does an extended protocol G' stay inside the intent's protocol G?
// Code only, no LLM. It reads the two Scribble texts the compiler emits (the texts nuScr
// validates), not the compiler's internal tree, so it checks the compiler's output rather than
// trusting it (translation validation).
//
// Alphabets. Every interaction is (from, to, label). The business alphabet B is the set of
// interactions of G whose label is not a compiler notice of G. Every other interaction of G'
// is erased by h (notices, the honest options, relays, the interim result); h also erases G's
// own notices. Among the erased labels of G', the stop openers (the first message of a "not
// decided" or "not yet" branch that ends the process) and the stop marks (the interim result)
// are named by the compiler's metadata.
//
// Checks (each failure comes back with an example path of G'):
//   C1 prefix safety:   every prefix w of G' has h(w) a prefix of G   (no new business behaviour)
//   C2 honest end:      every complete path of G' either completes G (h(w) a complete path of G),
//                       or opened a stop, sent no business message after it, and delivered a stop
//                       mark to the final recipient
//   C3 nothing lost:    every complete path of G is h(w) of a complete path of G' that opens no stop
//   C5 same budgets:    every loop of G keeps its `// @max` budgets in G'
//   C6 stop obligations: every stop path sends what the intent requires on every ending (options.onStop);
//                       a compensation (options.compensations) may be sent only after a stop opened
// C4 (G' well formed, projectable, free of deadlock) is nuScr's verdict on G', checked by the caller.

const MSG = /^\s*(\w+)\s*\(([^)]*)\)\s*from\s+(\w+)\s+to\s+(\w+)\s*;\s*$/;
const MAX_PATH = 60;

// Scribble global protocol text -> { roles, body } (a list of items, nested)
function parse(text) {
  const lines = String(text).split(/\r?\n/);
  const head = lines.findIndex((l) => /^\s*global\s+protocol\s+/.test(l));
  if (head < 0) throw new Error('no "global protocol" header');
  const roles = [...lines[head].matchAll(/role\s+(\w+)/g)].map((m) => m[1]);
  let i = head + 1;
  const maxNotes = [];                       // { rec, labels, n }
  function block(recs) {
    const items = [];
    for (; i < lines.length; i++) {
      const raw = lines[i];
      const line = raw.trim();
      if (!line) continue;
      const max = /^\/\/\s*@max\s+([\w,]+)\s+(\d+)/.exec(line);
      if (max) { maxNotes.push({ rec: recs[recs.length - 1] || null, labels: max[1].split(','), n: Number(max[2]) }); continue; }
      if (line.startsWith('//')) continue;
      let m;
      if ((m = MSG.exec(line))) { items.push({ t: 'msg', label: m[1], from: m[3], to: m[4] }); continue; }
      if ((m = /^choice\s+at\s+(\w+)\s*\{$/.exec(line))) {
        i++; const branches = [block(recs)];
        while (/^\}\s*or\s*\{$/.test(lines[i].trim())) { i++; branches.push(block(recs)); }
        items.push({ t: 'choice', at: m[1], branches });
        continue;
      }
      if ((m = /^rec\s+(\w+)\s*\{$/.exec(line))) { i++; items.push({ t: 'rec', name: m[1], body: block([...recs, m[1]]) }); continue; }
      if ((m = /^continue\s+(\w+)\s*;$/.exec(line))) { items.push({ t: 'continue', name: m[1] }); continue; }
      if (line === '}' || /^\}\s*or\s*\{$/.test(line)) return items;   // the caller consumes the brace
      throw new Error(`unreadable line: ${line}`);
    }
    return items;
  }
  const body = block([]);
  return { roles, body, maxNotes };
}

// items -> a labelled transition system: node = { edges: [{ key, label, from, to, target }], eps: [ids] }
function lts(parsed) {
  const nodes = [];
  const node = () => { nodes.push({ edges: [], eps: [] }); return nodes.length - 1; };
  const END = node();
  function build(items, k, env) {
    if (!items.length) return k;
    const [first, ...rest] = items;
    if (first.t === 'msg') {
      const n = node();
      const target = build(rest, k, env);
      nodes[n].edges.push({ key: `${first.from}->${first.to}:${first.label}`, label: first.label, from: first.from, to: first.to, target });
      return n;
    }
    const after = build(rest, k, env);
    if (first.t === 'choice') {
      const n = node();
      for (const b of first.branches) nodes[n].eps.push(build(b, after, env));
      return n;
    }
    if (first.t === 'rec') {
      const n = node();
      nodes[n].eps.push(build(first.body, after, { ...env, [first.name]: n }));
      return n;
    }
    if (first.t === 'continue') {
      if (env[first.name] === undefined) throw new Error(`continue ${first.name} outside its rec`);
      const n = node();
      nodes[n].eps.push(env[first.name]);
      return n;
    }
    throw new Error(`unknown item ${first.t}`);
  }
  const start = build(parsed.body, END, {});
  return { nodes, start, END };
}

// the closure of a set of nodes under eps and under the edges the predicate erases
function closure(sys, set, erased) {
  const out = new Set(set); const todo = [...set];
  while (todo.length) {
    const n = todo.pop();
    const next = [...sys.nodes[n].eps, ...sys.nodes[n].edges.filter((e) => erased(e)).map((e) => e.target)];
    for (const m of next) if (!out.has(m)) { out.add(m); todo.push(m); }
  }
  return out;
}
const keyOf = (set) => [...set].sort((a, b) => a - b).join(',');

// the label classes of a compile result (metadata of the compiler, read only to name classes)
function classesOf(compiled) {
  const notices = new Set(Object.keys(compiled.notices || {}));
  const stopOpeners = new Set(Object.entries(compiled.notices || {})
    .filter(([, n]) => (n.kind === 'not_decided' || n.kind === 'not_yet') && n.stop).map(([l]) => l));
  const stopMarks = new Set(Object.keys(compiled.stopMarks || {}));
  return { notices, stopOpeners, stopMarks };
}

// base, ext: { source, notices, stopMarks } (compile results); options:
//   final          the final recipient (the stop mark must reach it)
//   shares         labels of declared information-flow messages (rule R4)
//   compensations  labels the intent sanctions on a stop path only (a rule cites them), e.g. "release the reservation"
//   onStop         [{ rule, labels }]: what every stop path must still send (C6), e.g. "never leave a reservation in place"
//   outcomes       the mechanism's outcome labels (outcome mode): only interactions with these labels
//                  are business; every other interaction is deliberation and is erased, so asking for a sample or an
//                  opinion is allowed, and C1 refuses only an outcome the intent's protocol cannot produce there
function check(base, ext, { final = null, shares = [], compensations = [], onStop = [], outcomes = null } = {}) {
  const pb = parse(base.source); const pe = parse(ext.source);
  const G = lts(pb); const E = lts(pe);
  const cb = classesOf(base); const ce = classesOf(ext);
  const business = new Set();
  const outcomeSet = Array.isArray(outcomes) ? new Set(outcomes) : null;
  for (const n of G.nodes) for (const e of n.edges) if (outcomeSet ? outcomeSet.has(e.label) : !cb.notices.has(e.label)) business.add(e.key);
  const shareLabels = new Set(shares);
  const findings = [];
  const isBiz = (e) => business.has(e.key);
  const erasedG = (e) => !isBiz(e);
  const opensStop = (e) => ce.stopOpeners.has(e.label);
  const marks = (e) => ce.stopMarks.has(e.label) && (!final || e.to === final);
  // labels of G' that are neither business, nor compiler-made, nor a declared share: new behaviour
  const comp = new Set(compensations);
  const known = new Set([...ce.notices, ...ce.stopMarks, ...Object.keys(ext.relays || {}), ...Object.keys(ext.restatements || {}),
    ...shareLabels, ...comp]);
  const isComp = (e) => !isBiz(e) && comp.has(e.label);
  // a rule is met by one of its labels, or (markOk: it only tells the final recipient) by the stop mark to that recipient
  const ruleBits = (e) => onStop.reduce((m, r, i) => ((r.labels || []).includes(e.label) || (r.markOk && marks(e)) ? m | (1 << i) : m), 0);
  const allBits = (1 << onStop.length) - 1;
  const unknownE = (e) => (outcomeSet ? outcomeSet.has(e.label) && !isBiz(e) : !isBiz(e) && !known.has(e.label));

  // C1 + C2: search the product of G' (one node, a phase) with the subset of G it can be in
  // phase: 0 normal, 1 stop opened, 2 stop mark delivered; mask: the onStop rules met so far on the path
  const startS = closure(G, [G.start], erasedG);
  const seen = new Map();
  const queue = [{ q: E.start, S: startS, phase: 0, mask: 0, path: [] }];
  const push = (q, S, phase, path, mask) => {
    const k = `${q}|${phase}|${mask}|${keyOf(S)}`;
    if (seen.has(k)) return;
    seen.set(k, true);
    queue.push({ q, S, phase, mask, path });
  };
  const note = (kind, msg, path, extra = {}) => {
    if (findings.some((f) => f.kind === kind && f.message === msg)) return;
    findings.push({ kind, message: msg, path: path.slice(0, MAX_PATH), ...extra });
  };
  const step = (S, e) => {
    const out = new Set();
    for (const n of S) for (const g of G.nodes[n].edges) if (g.key === e.key) out.add(g.target);
    return closure(G, out, erasedG);
  };
  while (queue.length) {
    const { q, S, phase, mask, path } = queue.shift();
    if (q === E.END) {
      if (phase === 0 && !S.has(G.END)) note('C2', 'a path of the extension completes where the intent\'s protocol cannot complete', path);
      if (phase === 1) note('C2', 'a stop path ends without the stop mark reaching the final recipient', path);
      if (phase > 0 && (mask & allBits) !== allBits) {
        const missed = onStop.filter((r, i) => !(mask & (1 << i))).map((r) => r.rule);
        note('C6', `a stop path does not meet what the intent requires on every ending: ${missed.join('; ').slice(0, 200)}`, path);
      }
      continue;
    }
    const nd = E.nodes[q];
    for (const m of nd.eps) push(m, S, phase, path, mask);
    for (const e of nd.edges) {
      const p2 = path.length < MAX_PATH ? [...path, e.key] : path;
      const m2 = mask | ruleBits(e);
      if (unknownE(e)) {
        note('C1', outcomeSet ? `${e.key} is an outcome the intent's protocol never produces between these roles`
          : `${e.key} is not an interaction of the intent's protocol, nor one the compiler makes`, p2, { label: e.key, afterStop: phase > 0 });
        continue;
      }
      if (isComp(e)) {
        if (phase === 0) { note('C1', `${e.key} is a compensation the intent allows only after a stop, sent before one`, p2); continue; }
        push(e.target, S, phase, p2, m2);
        continue;
      }
      if (isBiz(e)) {
        if (phase > 0 && comp.has(e.label)) { push(e.target, S, phase, p2, m2); continue; }   // a cited compensation
        if (phase > 0) { note('C2', `${e.key} is a business message sent after the process stopped`, p2); continue; }
        const S2 = step(S, e);
        if (!S2.size) { note('C1', `${e.key} is sent where the intent's protocol does not allow it`, p2); continue; }
        push(e.target, S2, phase, p2, m2);
        continue;
      }
      let ph = phase;
      if (opensStop(e) && ph === 0) ph = 1;
      if (marks(e) && ph === 1) ph = 2;
      push(e.target, S, ph, p2, m2);
    }
  }

  // C3: every complete path of G has a complete stop-free path of G' with the same business trace
  const erasedE3 = (e) => !isBiz(e) && !opensStop(e);
  const closE = (set) => closure(E, set, erasedE3);
  const seen3 = new Set();
  const q3 = [{ g: G.start, T: closE([E.start]), path: [] }];
  while (q3.length) {
    const { g, T, path } = q3.shift();
    const k = `${g}|${keyOf(T)}`;
    if (seen3.has(k)) continue;
    seen3.add(k);
    if (g === G.END) { if (!T.has(E.END)) note('C3', 'a complete path of the intent\'s protocol has no stop-free counterpart in the extension', path); continue; }
    const nd = G.nodes[g];
    for (const m of nd.eps) q3.push({ g: m, T, path });
    for (const e of nd.edges) {
      if (!isBiz(e)) { q3.push({ g: e.target, T, path }); continue; }
      const p2 = path.length < MAX_PATH ? [...path, e.key] : path;
      const out = new Set();
      for (const n of T) for (const x of E.nodes[n].edges) if (x.key === e.key) out.add(x.target);
      if (!out.size) { note('C3', `${e.key} of the intent's protocol is no longer possible in the extension`, p2); continue; }
      q3.push({ g: e.target, T: closE(out), path: p2 });
    }
  }

  // C5: the budgets of every loop of G, unchanged in G'
  const budgets = (p) => {
    const m = new Map();
    for (const x of p.maxNotes) { const k = x.rec || '(top)'; m.set(k, [...(m.get(k) || []), x.n].sort((a, b) => a - b)); }
    return m;
  };
  const bb = budgets(pb); const be = budgets(pe);
  for (const [rec, ns] of bb) {
    const ens = be.get(rec) || [];
    if (!ns.every((n) => ens.includes(n))) note('C5', `loop ${rec} has budgets [${ns}] in the intent's protocol, [${ens}] in the extension`, []);
    if (ens.some((n) => ns.length && n > Math.max(...ns))) note('C5', `loop ${rec} gets a larger budget in the extension`, []);
  }

  return { ok: findings.length === 0, findings, business: business.size, states: { base: G.nodes.length, ext: E.nodes.length } };
}

module.exports = { check, classesOf, lts, parse };
