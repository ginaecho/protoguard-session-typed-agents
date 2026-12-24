'use strict';
// Loop bounds: termination for protocols with loops, all in code.
// nuScr proves a projected protocol cannot deadlock, but a loop whose exit is a choice
// (`rec X { ... choice at R { exit } or { ...; continue X } }`) may legally repeat forever.
// A bound is written in the protocol as a comment that nuScr ignores:
//     Dispute(reason: String) from AccountsPayable to SupplierA;   // @max Dispute 3
// The gate then admits at most 3 Dispute messages per session and the scheduler stops
// offering it, so the decider must take another branch. `stjp plan` rejects a protocol
// with an unbounded loop, or with a bound on a message that has no alternative.

// `// @max A 3` bounds A; `// @max A,B 3` gives A and B one shared budget of 3 (the repeating
// branches of one loop)
const BOUND = /\/\/\s*@max\s+([\w,]+)\s+(\d+)/g;
// `// @unbounded A,B`: the intent sets no limit on that loop ("as many times as needed"), so the
// protocol carries no cap; the loop counts as deliberately bounded for the checks, and the runtime
// never exhausts it (its own step budget still ends a run that does not finish)
const UNBOUNDED = /\/\/\s*@unbounded\s+([\w,]+)/g;

function parseBounds(source) {
  const bounds = {};
  for (const m of String(source).matchAll(BOUND)) for (const l of m[1].split(',').filter(Boolean)) bounds[l] = Number(m[2]);
  for (const m of String(source).matchAll(UNBOUNDED)) for (const l of m[1].split(',').filter(Boolean)) bounds[l] = Infinity;
  return bounds;
}

// label -> the labels that share its budget (a label alone when it has no group)
function parseBoundGroups(source) {
  const groups = {};
  for (const m of [...String(source).matchAll(BOUND), ...String(source).matchAll(UNBOUNDED)]) {
    const list = m[1].split(',').filter(Boolean);
    for (const l of list) groups[l] = list;
  }
  return groups;
}

// strongly connected components (Tarjan) of one EFSM that contain a cycle
function cyclicComponents(efsm) {
  const edges = {};
  for (const t of efsm.transitions) (edges[t.src] = edges[t.src] || []).push(t);
  const index = {}; const low = {}; const onStack = new Set(); const stack = []; const out = [];
  let next = 0;
  const visit = (v) => {
    index[v] = low[v] = next++;
    stack.push(v); onStack.add(v);
    for (const t of edges[v] || []) {
      if (index[t.dst] === undefined) { visit(t.dst); low[v] = Math.min(low[v], low[t.dst]); }
      else if (onStack.has(t.dst)) low[v] = Math.min(low[v], index[t.dst]);
    }
    if (low[v] !== index[v]) return;
    const comp = new Set();
    let w;
    do { w = stack.pop(); onStack.delete(w); comp.add(w); } while (w !== v);
    const inner = efsm.transitions.filter((t) => comp.has(t.src) && comp.has(t.dst));
    if (inner.length) out.push(inner);
  };
  for (const s of efsm.states) if (index[s] === undefined) visit(s);
  return out;
}

// problems with the bounds of a projected protocol: [] when every loop is bounded
function check(analysis, bounds) {
  const problems = [];
  const labels = new Set(Object.values(analysis.efsms).flatMap((e) => e.transitions.map((t) => t.label)));
  for (const label of Object.keys(bounds)) {
    if (!labels.has(label)) problems.push(`@max names ${label}, which is not a message of this protocol.`);
  }
  const reported = new Set();
  for (const [role, efsm] of Object.entries(analysis.efsms)) {
    for (const loop of cyclicComponents(efsm)) {
      const loopLabels = [...new Set(loop.map((t) => t.label))].sort();
      if (loopLabels.some((l) => bounds[l] > 0)) continue;
      const key = loopLabels.join(',');
      if (reported.has(key)) continue;
      reported.add(key);
      problems.push(`the loop through ${loopLabels.join(', ')} (seen by ${role}) has no bound: it may repeat ` +
        'forever. Add `// @max <Label> <n>` for a message the loop must send each round.');
    }
    // a bounded send needs another send from the same state, or the session stalls at the bound
    for (const t of efsm.transitions) {
      if (t.dir !== 'send' || !(bounds[t.label] > 0)) continue;
      const alternatives = efsm.transitions.filter((x) => x.src === t.src && x.dir === 'send' && x.label !== t.label);
      if (!alternatives.length) {
        problems.push(`${role} has no other choice where it sends ${t.label}: when the bound is reached the ` +
          `session would stall. Bound a message at a choice that has another branch (for example an Escalate branch).`);
      }
    }
  }
  return [...new Set(problems)];
}

// ---- The global check, on the protocol text -------------------------------------------
// `check` above looks at each role alone. That is not sound: it accepts a loop with an
// unbounded branch when some other branch of the same loop is bounded. And it is too strict:
// a role that sends inside a loop that another role controls looks unbounded to itself.
// `checkSource` looks at the whole protocol instead:
//   1. every path from a loop's start back to it passes a bounded message, and
//   2. at every choice inside a loop, some branch starts with an unbounded message, so the
//      decider can always leave once the bounds are used up.
// It understands messages, choice, rec and continue. For other syntax it returns null and
// the caller falls back to `check`.

function parseProtocol(source) {
  const text = String(source).replace(/\/\/[^\n]*/g, ' ').replace(/\/\*[\s\S]*?\*\//g, ' ');
  const head = /global\s+protocol\s+\w+\s*\(([^)]*)\)\s*\{/.exec(text);
  if (!head) return null;
  let pos = head.index + head[0].length;
  const tokens = [];
  const re = /\s*(\w+|[{}();:,<>.]|\S)/y;
  re.lastIndex = pos;
  for (let m = re.exec(text); m; m = re.exec(text)) tokens.push(m[1]);
  let i = 0;
  const peek = () => tokens[i];
  const next = () => tokens[i++];
  const expect = (t) => { if (tokens[i] !== t) throw new Error(`expected ${t} at token ${i}`); i++; };
  function block() {
    const stmts = [];
    while (i < tokens.length && peek() !== '}') stmts.push(stmt());
    expect('}');
    return stmts;
  }
  function stmt() {
    const t = next();
    if (t === 'choice') {
      expect('at'); const at = next(); expect('{');
      const branches = [block()];
      while (peek() === 'or') { next(); expect('{'); branches.push(block()); }
      return { t: 'choice', at, branches };
    }
    if (t === 'rec') { const name = next(); expect('{'); return { t: 'rec', name, body: block() }; }
    if (t === 'continue') { const name = next(); expect(';'); return { t: 'continue', name }; }
    if (/^\w+$/.test(t) && peek() === '(') {
      let depth = 0;
      do { const x = next(); if (x === '(') depth++; if (x === ')') depth--; } while (depth > 0 && i < tokens.length);
      expect('from'); const from = next(); expect('to'); const to = next();
      if (peek() !== ';') throw new Error('unsupported: several receivers');
      expect(';');
      return { t: 'msg', label: t, from, to };
    }
    throw new Error(`unsupported statement ${t}`);
  }
  try { return block(); } catch (e) { return null; }
}

function checkSource(source, loopBounds) {
  const body = parseProtocol(source);
  if (!body) return null;
  const problems = [];
  const bounded = (label) => loopBounds[label] > 0;
  // all statements reachable after position k of a list, as a tail: [stmts, index] pairs
  function walkLoop(L) {
    // depth-first over paths of the loop body; `seen`: a bounded message on this path
    const visited = new Set();
    const go = (stmts, k, rest, seen) => {
      const key = `${stmts.id}:${k}:${rest.map((r) => `${r[0].id}:${r[1]}`).join('/')}:${seen}`;
      if (visited.has(key)) return;
      visited.add(key);
      if (k >= stmts.length) { if (rest.length) go(rest[0][0], rest[0][1], rest.slice(1), seen); return; }
      const s = stmts[k];
      if (s.t === 'msg') { go(stmts, k + 1, rest, seen || bounded(s.label)); return; }
      if (s.t === 'continue') {
        if (s.name === L && !seen) problems.push(`the loop ${L} can repeat without a bounded message on the way: add \`// @max <Label> <n>\` for the first message of the branch that repeats.`);
        return;                               // another loop's continue: that loop's own check
      }
      if (s.t === 'choice') { for (const b of s.branches) go(b, 0, [[stmts, k + 1], ...rest], seen); return; }
      if (s.t === 'rec') go(s.body, 0, [[stmts, k + 1], ...rest], seen);
    };
    return go;
  }
  let nextId = 0;
  (function ids(stmts) {
    stmts.id = nextId++;
    for (const s of stmts) {
      if (s.t === 'choice') s.branches.forEach(ids);
      if (s.t === 'rec') ids(s.body);
    }
  })(body);
  (function loops(stmts, inLoop) {
    for (const s of stmts) {
      if (s.t === 'rec') { walkLoop(s.name)(s.body, 0, [], false); loops(s.body, true); }
      if (s.t === 'choice') {
        if (inLoop) {
          const firsts = s.branches.map((b) => b.find((x) => x.t === 'msg'));
          if (firsts.every((f) => f && bounded(f.label))) {
            problems.push(`every branch of the choice at ${s.at} starts with a bounded message: once the bounds are used up, ${s.at} cannot go on. Leave one branch unbounded.`);
          }
        }
        s.branches.forEach((b) => loops(b, inLoop));
      }
    }
  })(body, false);
  return [...new Set(problems)];
}

// how often a bounded label, or any label of its group, has been admitted in this session
function used(session, label) {
  const group = new Set(((session.boundGroups || {})[label]) || [label]);
  return session.log.filter((e) => e.kind === 'send' && group.has(e.label)).length;
}

const exhausted = (session, label) => {
  const max = (session.bounds || {})[label];
  return max > 0 && used(session, label) >= max;
};

module.exports = { check, checkSource, cyclicComponents, exhausted, parseBoundGroups, parseBounds, parseProtocol, used };
