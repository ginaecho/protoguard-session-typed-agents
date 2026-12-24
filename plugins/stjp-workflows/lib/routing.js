'use strict';
// Routing and judgement. A decision of a workflow is one of two kinds:
//
//   routing    every branch has "if": an expression over values already sent. The program takes the branch
//              whose condition holds; no role is asked to choose.
//   judgement  no branch has "if": the role named in "by" chooses, and may say it cannot decide.
//
// A role's judgement enters a routing condition only as a value that role sent earlier (FraudReport.verdict).
// This module classifies decisions and decides, exactly, whether a routing decision's conditions are
// exclusive (at most one branch holds) and exhaustive (some branch holds) for every combination of values:
//
//   - a comparison of numbers, dates or counts is a linear constraint (fields added, subtracted, multiplied or
//     divided by numbers); a set of them is decided by Fourier-Motzkin elimination, with a witness;
//   - a comparison of words, text or Bool values is decided by trying every value that can make a
//     difference: the words of a word list, true and false, the texts the conditions name, and one value
//     unlike all of them per text field.
//
// Int, Date and count fields are whole numbers: a strict bound is tightened to a whole one before elimination.
const facts = require('./facts');

const CMP = new Set(['>', '>=', '<', '<=', '==', '!=']);
const ISO = /^\d{4}-\d{2}-\d{2}$/;
const DAY = 86400000;
const dayOf = (s) => Math.round(Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)) / DAY);
const isoOf = (d) => new Date(d * DAY).toISOString().slice(0, 10);

class Unsupported extends Error {}

function kindOfDecision(d) {
  const bs = Array.isArray(d && d.branches) ? d.branches : [];
  const n = bs.filter((b) => b && b.if !== undefined).length;
  return n === 0 ? 'judgement' : n === bs.length ? 'routing' : 'mixed';
}

// the kind of value a Label.field holds: 'real' | 'int' | 'date' | 'bool' | 'words' | 'text'
function valueKind(spec) {
  if (!spec) return null;
  const t = spec.type;
  if (Array.isArray(t)) return 'words';
  return { Money: 'real', Number: 'real', Int: 'int', Date: 'date', Bool: 'bool', Text: 'text' }[t] || 'text';
}

// a linear form { c: { ref: coefficient }, k } of a numeric expression, or Unsupported
function linear(n, kindOf) {
  const add = (x, y, s = 1) => {
    const c = { ...x.c };
    for (const [r, v] of Object.entries(y.c)) c[r] = (c[r] || 0) + s * v;
    return { c, k: x.k + s * y.k };
  };
  const scale = (x, f) => ({ c: Object.fromEntries(Object.entries(x.c).map(([r, v]) => [r, v * f])), k: x.k * f });
  const isConst = (x) => Object.values(x.c).every((v) => v === 0);
  if (n.k === 'num') return { c: {}, k: n.v };
  if (n.k === 'str') {
    if (ISO.test(n.v)) return { c: {}, k: dayOf(n.v) };
    throw new Unsupported(`the text '${n.v}' is compared as a number`);
  }
  if (n.k === 'ref') {
    const k = kindOf(n.v);
    if (k === 'real' || k === 'int' || k === 'date') return { c: { [n.v]: 1 }, k: 0 };
    throw new Unsupported(`${n.v} is not a number or a date`);
  }
  if (n.k === 'bool') throw new Unsupported('true or false is compared as a number');
  if (n.op === 'neg') return scale(linear(n.a, kindOf), -1);
  if (n.op === '+' || n.op === '-') return add(linear(n.a, kindOf), linear(n.b, kindOf), n.op === '+' ? 1 : -1);
  if (n.op === '*') {
    const a = linear(n.a, kindOf); const b = linear(n.b, kindOf);
    if (isConst(a)) return scale(b, a.k);
    if (isConst(b)) return scale(a, b.k);
    throw new Unsupported('two fields are multiplied');
  }
  if (n.op === '/') {
    const a = linear(n.a, kindOf); const b = linear(n.b, kindOf);
    if (isConst(b) && b.k !== 0) return scale(a, 1 / b.k);
    throw new Unsupported('a field divides');
  }
  throw new Unsupported(`"${n.op}" inside a comparison`);
}

const STRINGY = new Set(['words', 'text', 'bool']);
// the atoms of a condition: numeric comparisons (linear) and comparisons of words / text / Bool values
function atomsOf(tree, kindOf, out) {
  const strSide = (n) => (n.k === 'ref' && STRINGY.has(kindOf(n.v))) || (n.k === 'str' && !ISO.test(n.v)) || n.k === 'bool';
  (function walk(n) {
    if (!n) return;
    if (n.op === 'and' || n.op === 'or') { walk(n.a); walk(n.b); return; }
    if (n.op === 'not') { walk(n.a); return; }
    if (n.k === 'ref') {
      if (kindOf(n.v) !== 'bool') throw new Unsupported(`${n.v} stands alone but is not a Bool`);
      out.str.set(n, { a: n, b: { k: 'bool', v: true }, op: '==' });
      return;
    }
    if (n.k === 'bool') return;
    if (CMP.has(n.op)) {
      if (strSide(n.a) || strSide(n.b)) {
        if (n.op !== '==' && n.op !== '!=') throw new Unsupported(`words or text are compared with "${n.op}"`);
        for (const s of [n.a, n.b]) if (!(s.k === 'ref' || s.k === 'str' || s.k === 'bool')) throw new Unsupported('words or text in arithmetic');
        out.str.set(n, { a: n.a, b: n.b, op: n.op });
      } else {
        const problem = dateProblem(n, kindOf);
        if (problem) throw new Unsupported(problem);
        const l = linear({ op: '-', a: n.a, b: n.b }, kindOf);
        out.num.set(n, { lin: l, op: n.op });
      }
      return;
    }
    throw new Unsupported('a condition that is not a comparison');
  })(tree);
}

// a comparison of a Date field with a number: a date written without quotes (2026-12-20 is 2026 - 12 - 20)
function dateProblem(cmp, kindOf) {
  const dates = (n) => (!n ? false : n.k === 'ref' ? kindOf(n.v) === 'date' : n.k === 'str' ? ISO.test(n.v) : dates(n.a) || dates(n.b));
  const numbers = (n) => (!n ? false : n.k === 'num' ? true : n.k === 'ref' ? ['real', 'int'].includes(kindOf(n.v)) : numbers(n.a) || numbers(n.b));
  const a = dates(cmp.a); const b = dates(cmp.b);
  if ((a && !b && numbers(cmp.b)) || (b && !a && numbers(cmp.a))) {
    return 'a Date is compared with a number: write a date in quotes, as \'2026-12-20\' (without quotes it is the sum 2026 - 12 - 20)';
  }
  return null;
}
// every comparison of a condition or check with a Date on one side and a number on the other: error texts
function datesProblems(src, kindOf) {
  const out = [];
  let tree;
  try { tree = facts.parse(src); } catch (e) { return out; }
  (function walk(n) {
    if (!n) return;
    if (CMP.has(n.op)) { const p = dateProblem(n, kindOf); if (p) out.push(p); }
    walk(n.a); walk(n.b);
  })(tree);
  return out;
}

// ---------------------------------------------------------------- linear constraints

// a constraint: sum(c[x] * x) + k  (<, if strict, else <=)  0
function tighten(con, intVars) {
  const vars = Object.keys(con.c).filter((x) => con.c[x] !== 0);
  if (!vars.length || !vars.every((x) => intVars.has(x) && Number.isInteger(con.c[x]))) return con;
  // an integer sum: s < -k  is  s <= ceil(-k) - 1 ;  s <= -k  is  s <= floor(-k)
  const bound = con.strict ? Math.ceil(-con.k - 1e-9) - 1 : Math.floor(-con.k + 1e-9);
  return { c: con.c, k: -bound, strict: false };
}
function constraintsOf(lin, op, truth) {
  // lin op 0, or its negation when truth is false; '==' false and '!=' true are split by the caller
  const neg = { c: Object.fromEntries(Object.entries(lin.c).map(([r, v]) => [r, -v])), k: -lin.k };
  const le = (x, strict) => ({ c: x.c, k: x.k, strict });
  const o = truth ? op : { '>': '<=', '>=': '<', '<': '>=', '<=': '>', '==': '!=', '!=': '==' }[op];
  switch (o) {
    case '<': return [[le(lin, true)]];
    case '<=': return [[le(lin, false)]];
    case '>': return [[le(neg, true)]];
    case '>=': return [[le(neg, false)]];
    case '==': return [[le(lin, false), le(neg, false)]];
    case '!=': return [[le(lin, true)], [le(neg, true)]];
    default: throw new Unsupported(op);
  }
}
const EPS = 1e-9;
const MAX_CONS = 4000;
// a value for every variable that satisfies all constraints, or null
function solve(cons, intVars) {
  const vars = [...new Set(cons.flatMap((x) => Object.keys(x.c).filter((v) => x.c[v] !== 0)))];
  const stages = [];
  let cur = cons.map((x) => tighten(x, intVars));
  for (const v of vars) {
    stages.push({ v, cons: cur });
    const pos = []; const neg = []; const next = [];
    for (const x of cur) ((x.c[v] || 0) > EPS ? pos : (x.c[v] || 0) < -EPS ? neg : next).push(x);
    for (const p of pos) {
      for (const q of neg) {
        const fp = -q.c[v]; const fq = p.c[v];
        const c = {};
        for (const r of new Set([...Object.keys(p.c), ...Object.keys(q.c)])) {
          if (r === v) continue;
          const val = fp * (p.c[r] || 0) + fq * (q.c[r] || 0);
          if (Math.abs(val) > EPS) c[r] = val;
        }
        next.push({ c, k: fp * p.k + fq * q.k, strict: p.strict || q.strict });
      }
    }
    if (next.length > MAX_CONS) throw new Unsupported('too many constraints to check');
    cur = next;
  }
  for (const x of cur) if (x.strict ? !(x.k < -EPS) : !(x.k <= EPS)) return null;
  const val = {};
  for (let i = stages.length - 1; i >= 0; i--) {
    const { v, cons: cs } = stages[i];
    let lo = -Infinity; let loS = false; let hi = Infinity; let hiS = false;
    for (const x of cs) {
      const a = x.c[v] || 0;
      if (Math.abs(a) <= EPS) continue;
      let rest = x.k;
      for (const [r, cr] of Object.entries(x.c)) if (r !== v) rest += cr * (val[r] || 0);
      const b = -rest / a;
      if (a > 0) { if (b < hi || (b === hi && x.strict)) { hi = b; hiS = x.strict; } } else if (b > lo || (b === lo && x.strict)) { lo = b; loS = x.strict; }
    }
    let pick;
    if (intVars.has(v)) {
      const l = lo === -Infinity ? -Infinity : (loS ? Math.floor(lo + EPS) + 1 : Math.ceil(lo - EPS));
      const h = hi === Infinity ? Infinity : (hiS ? Math.ceil(hi - EPS) - 1 : Math.floor(hi + EPS));
      if (l > h) return null;              // a whole number does not fit (the elimination is over the reals)
      pick = l !== -Infinity ? l : h !== Infinity ? h : 0;
    } else if (lo !== -Infinity && hi !== Infinity) {
      if (lo > hi + EPS || (Math.abs(lo - hi) <= EPS && (loS || hiS))) return null;
      pick = loS || hiS ? (lo + hi) / 2 : lo;
    } else if (lo !== -Infinity) pick = loS ? lo + 1 : lo;
    else if (hi !== Infinity) pick = hiS ? hi - 1 : hi;
    else pick = 0;
    val[v] = pick;
  }
  return val;
}

// ---------------------------------------------------------------- one routing decision

const MAX_CASES = 200000;
// conds: the branches' "if" texts; kindOf(ref) -> value kind; words(ref) -> the words of a word list.
// Returns { overlaps: [{ i, j, witness }], gap: witness | null } or { unsupported: reason }.
function analyse(conds, kindOf, words = () => []) {
  let trees;
  const atoms = { num: new Map(), str: new Map() };
  try {
    trees = conds.map((c) => facts.parse(c));
    trees.forEach((t) => atomsOf(t, kindOf, atoms));
  } catch (e) {
    if (e instanceof Unsupported) return { unsupported: e.message };
    throw e;
  }
  const intVars = new Set();
  const lowerZero = [];
  const refs = new Set(conds.flatMap((c) => facts.refsOf(c)));
  for (const r of refs) {
    const k = kindOf(r);
    if (k === 'int' || k === 'date') intVars.add(r);
    if (r.endsWith(`.${facts.TIMES_SENT}`)) lowerZero.push({ c: { [r]: -1 }, k: 0, strict: false });   // a count is never negative
  }
  // the values of words / text / Bool fields worth trying
  const strRefs = [...refs].filter((r) => STRINGY.has(kindOf(r)));
  const consts = new Set();
  for (const a of atoms.str.values()) for (const s of [a.a, a.b]) if (s.k === 'str') consts.add(s.v);
  const texts = strRefs.filter((r) => kindOf(r) === 'text');
  const others = texts.map((_, i) => `\u0000another value ${i + 1}`);
  const candidates = strRefs.map((r) => {
    const k = kindOf(r);
    if (k === 'bool') return ['true', 'false'];
    if (k === 'words') return [...new Set(words(r))];
    return [...consts, ...others];
  });
  const numAtoms = [...atoms.num.entries()];
  const strCases = candidates.reduce((n, c) => n * Math.max(1, c.length), 1);
  if (numAtoms.length > 14 || strCases * 2 ** numAtoms.length > MAX_CASES) return { unsupported: 'too many values to try' };
  const strVal = (s, assign) => (s.k === 'ref' ? assign[s.v] : s.k === 'bool' ? String(s.v) : s.v);
  const overlaps = new Map(); let gap = null;
  const strAssign = {};
  const evalTree = (n, numTruth) => {
    if (n.op === 'and') return evalTree(n.a, numTruth) && evalTree(n.b, numTruth);
    if (n.op === 'or') return evalTree(n.a, numTruth) || evalTree(n.b, numTruth);
    if (n.op === 'not') return !evalTree(n.a, numTruth);
    if (n.k === 'bool') return n.v;
    if (atoms.num.has(n)) return numTruth.get(n);
    const a = atoms.str.get(n);
    const eq = String(strVal(a.a, strAssign)) === String(strVal(a.b, strAssign));
    return a.op === '==' ? eq : !eq;
  };
  const witnessText = (num) => {
    const parts = [];
    for (const r of strRefs) parts.push(`${r} = ${strAssign[r].startsWith('\u0000') ? '(a value no condition names)' : JSON.stringify(strAssign[r])}`);
    for (const [r, v] of Object.entries(num)) {
      if (r.endsWith(`.${facts.TIMES_SENT}`) || kindOf(r) === 'int') parts.push(`${r} = ${v}`);
      else if (kindOf(r) === 'date') parts.push(`${r} = ${isoOf(v)}`);
      else parts.push(`${r} = ${+v.toFixed(4)}`);
    }
    return parts.join(', ');
  };
  // every truth assignment of the numeric atoms that the numbers can meet, with a witness
  const numCases = [];
  (function each(i, truth, cons) {
    if (i === numAtoms.length) {
      const w = solve([...cons, ...lowerZero], intVars);
      if (w) numCases.push({ truth: new Map(truth), w });
      return;
    }
    const [node, { lin, op }] = numAtoms[i];
    for (const t of [true, false]) {
      for (const alt of constraintsOf(lin, op, t)) {
        truth.set(node, t);
        each(i + 1, truth, [...cons, ...alt]);
      }
    }
    truth.delete(node);
  })(0, new Map(), []);
  (function eachStr(i) {
    if (i === strRefs.length) {
      for (const nc of numCases) {
        const holds = trees.map((t) => evalTree(t, nc.truth));
        const on = holds.map((h, k) => (h ? k : -1)).filter((k) => k >= 0);
        for (let x = 0; x < on.length; x++) {
          for (let y = x + 1; y < on.length; y++) {
            const key = `${on[x]}/${on[y]}`;
            if (!overlaps.has(key)) overlaps.set(key, { i: on[x], j: on[y], witness: witnessText(nc.w) });
          }
        }
        if (!on.length && !gap) gap = witnessText(nc.w);
      }
      return;
    }
    for (const v of candidates[i]) { strAssign[strRefs[i]] = v; eachStr(i + 1); }
  })(0);
  return { overlaps: [...overlaps.values()], gap };
}

// ---------------------------------------------------------------- the words of a routing branch

// a routing branch is taken by the program on values alone, so its "when" must not say that a role acts or
// judges: a role's name, or a verb of judgement (English; the list is short on purpose: a word a value can
// mean, such as "clear" or "passed", is left out)
const JUDGING = /\b(approve[sd]?|reject(s|ed)?|decline[sd]?|refuse[sd]?|den(y|ies|ied)|accept(s|ed)?|grant(s|ed)?|authori[sz]e[sd]?|eligible|ineligible|decides?|chooses?|judges?)\b/i;
function spaced(role) { return role.replace(/([a-z0-9])([A-Z])/g, '$1 $2'); }
// values: the texts the branch's own condition compares with (a verdict "approved" that a role sent earlier is a value)
function judgementWords(when, roles, values = []) {
  let text = String(when || '');
  for (const v of values) if (v) text = text.replace(new RegExp(`\\b${String(v).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`, 'gi'), ' ');
  const found = [];
  for (const r of roles) {
    for (const form of new Set([r, spaced(r)])) {
      const re = new RegExp(`\\b${form.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`, 'i');
      if (re.test(text)) { found.push(`the role ${r}`); break; }
    }
  }
  const m = text.match(JUDGING);   // matched on the text without the condition's own values
  if (m) found.push(`"${m[0]}"`);
  return found;
}

// R7: the words of a judgement branch that state a condition on values (a number, a date, a comparison, a period):
// "declines leave inside the blackout period", "approves amounts up to 1000 USD". Such an outcome is fixed by the
// values, not by the role's discretion; returns the words found, or null. English only, a safety net like R4.
const VALUE_CONDITION = new RegExp([
  String.raw`\b\d{4}-\d{2}-\d{2}\b`,
  String.raw`\b\d[\d,.]*\s*(?:%|usd|eur|gbp|chf|jpy|dollars?|euros?|days?|weeks?|months?|years?|hours?|items?|units?)?(?=\W|$)`,
  String.raw`\b(?:above|below|more than|less than|fewer than|at least|at most|or less|or more|exceed(?:s|ing)?|higher than|lower than|greater than|up to)\b`,
  String.raw`\b(?:inside|outside|within|during|before|after)\s+(?:the\s+)?(?:[a-z-]+\s+){0,3}(?:period|window|range|limit|dates?|deadline|blackout)\b`,
].join('|'), 'i');
function statedValueCondition(when) {
  const m = String(when || '').match(VALUE_CONDITION);
  return m ? m[0].trim() : null;
}

module.exports = { kindOfDecision, valueKind, analyse, judgementWords, statedValueCondition, datesProblems, solve, Unsupported };
