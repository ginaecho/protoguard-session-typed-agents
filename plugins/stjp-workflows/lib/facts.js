'use strict';
// Typed facts: what a message must contain, where each value may come from, and conditions
// worked out by code. No LLM is involved here.
//
// A workflow message may declare fields:
//   {"message": {"from": "SupplierA", "to": "Procurement", "label": "QuoteA",
//                "fields": {"unit_price": {"type": "Money", "source": "material"},
//                           "delivery_date": {"type": "Date", "source": "material"},
//                           "loss_date": {"type": "Date", "source": "material", "conflict_check": "the date of the loss"}},
//                "checks": ["GoodsReceipt.received_date >= Delivery.delivery_date"]}}
//   type:   Money | Number (a decimal number), Int, Date (YYYY-MM-DD), Bool, Text, or a list of
//           allowed words, e.g. ["clear", "suspicious"]
//   source: material  - the value must appear in the sender's own material (its brief's "material")
//           received  - the value must come from a message the sender received, or its material,
//                       or simple arithmetic on those (a sum, a difference, a product)
//           decided   - the sender decides it (a verdict, a date it records now); the default for
//                       Text, Bool and word lists
//   conflict_check: what the fact is, in words; before the sender sends this message, a classifier
//           asks whether the facts it holds give two or more different values for it (see referee.js)
//   may_be_missing: true when the material may lack this one value (an amount "not supplied", a
//           document that may be absent). The sender then writes "not supplied" for that field and the
//           message still goes; the receiver decides what the gap means. A condition that reads the
//           field stays open. Without the flag a value is required, and a sender whose facts do not
//           give it can only take the message's "not yet" option.
// A decision branch may carry "if": an expression over fields, e.g. "Requisition.total > 10000".
// The program removes a branch whose condition is false; a condition whose values are not known
// yet leaves the branch open.
// The compiler writes the fields into the protocol's payload (Money/Number -> Double, Int -> Int,
// Date/Text/word list -> String, Bool -> Bool, plus "note: String" for free text), so nuScr
// validates them and the gate checks the types.

const { SCRIBBLE_KEYWORDS } = require('./mpst/gtype');
const NAME = /^[a-z][A-Za-z0-9_]*$/;
const NUMERIC = new Set(['Money', 'Number', 'Int']);
const TYPES = new Set(['Money', 'Number', 'Int', 'Date', 'Bool', 'Text']);
const SOURCES = new Set(['material', 'received', 'decided']);
const SCRIBBLE = { Money: 'Double', Number: 'Double', Int: 'Int', Date: 'String', Bool: 'Bool', Text: 'String' };
const RESERVED = new Set(['note', 'content', 'to', 'label', 'payload', 'blocked', 'confidence']);

// a type written in another case or spelling ("number", "string", "boolean") is that type; a
// description of several words written where the type belongs ("the room number") is Text; an
// unknown one-word type ("Price") stays an error
const SPELLING = { money: 'Money', currency: 'Money', amount: 'Money', number: 'Number', decimal: 'Number', float: 'Number', double: 'Number',
  int: 'Int', integer: 'Int', count: 'Int', date: 'Date', bool: 'Bool', boolean: 'Bool', text: 'Text', string: 'Text', str: 'Text' };
const typeOf = (t) => (t === undefined || t === null || t === '' ? 'Text' : Array.isArray(t) || TYPES.has(t) ? t
  : typeof t === 'string' ? SPELLING[t.trim().toLowerCase()] || (/\s/.test(t.trim()) ? 'Text' : t) : t);
const typeName = (t) => (Array.isArray(t) ? `one of ${t.map((w) => JSON.stringify(w)).join(', ')}` : t);
const isWords = (t) => Array.isArray(t) && t.length > 0 && t.every((w) => typeof w === 'string' && w.trim());

// the value a sender writes for a may_be_missing field its material does not give: the gate accepts
// only these words (isNotSupplied), so that a gap is written down, not left out
const MISSING = 'not supplied';
const isNotSupplied = (v) => typeof v === 'string' && /^not supplied$/i.test(v.trim());
// a value a condition cannot use: absent, empty, or written as not supplied
const isMissing = (v) => v === undefined || v === null || v === '' || isNotSupplied(v);

// the fields of a message, normalised: { name: { type, source, conflict_check, may_be_missing } }, or null
function fieldsOf(message) {
  const f = message && message.fields;
  if (!f || typeof f !== 'object' || Array.isArray(f) || !Object.keys(f).length) return null;
  const out = {};
  for (const [name, spec0] of Object.entries(f)) {
    const spec = typeof spec0 === 'string' || Array.isArray(spec0) ? { type: spec0 } : (spec0 || {});
    const type = typeOf(spec.type);
    const checkable = NUMERIC.has(type) || type === 'Date';
    const source = spec.source || (checkable ? 'material' : 'decided');
    out[name] = { type, source, ...(spec.conflict_check ? { conflict_check: String(spec.conflict_check) } : {}),
      ...(spec.may_be_missing ? { may_be_missing: true } : {}) };
  }
  return out;
}

// problems with one message's fields and checks (texts), for the compiler's REJECTED list
function problems(message, where) {
  const out = [];
  const f = message && message.fields;
  if (f !== undefined && (typeof f !== 'object' || Array.isArray(f) || f === null)) {
    return [`${where}: "fields" must be an object {"name": {"type": ..., "source": ...}}`];
  }
  const identities = new Map();
  for (const [name, spec] of Object.entries(fieldsOf(message) || {})) {
    if (!NAME.test(name)) out.push(`${where}: field "${name}" must be lower case letters, digits and _ (starting with a letter)`);
    if (RESERVED.has(name)) out.push(`${where}: field name "${name}" is reserved; choose another`);
    if (!TYPES.has(spec.type) && !isWords(spec.type)) {
      out.push(`${where}: field ${name} has type ${JSON.stringify(spec.type)}; use Money, Number, Int, Date, Bool, Text or a list of words`);
    }
    if (!SOURCES.has(spec.source)) out.push(`${where}: field ${name} has source ${JSON.stringify(spec.source)}; use material, received or decided`);
    if (spec.source === 'material' && spec.conflict_check) {
      // English provenance qualifiers catch document-scoped facts, not semantic aliases or arbitrary paraphrases.
      const scoped = /\b(?:stated|given|written|shown|recorded|listed|reported)\s+(?:on|in|by)\b|\baccording\s+to\b|\bper\s+the\b/i.test(spec.conflict_check);
      const identity = `${JSON.stringify(spec.type)}:${spec.conflict_check.toLowerCase().replace(/\s+/g, ' ').trim()}`;
      if (scoped || identities.has(identity)) {
        out.push(`${where}: field ${name}${identities.has(identity) ? ` repeats ${identities.get(identity)}` : ' names a source instead of the fact'}. ` +
          'Name the field by the fact, not the document: when the documents disagree, that is the conflict the field exists to stop on');
      }
      identities.set(identity, name);
    }
    const raw = f[name];
    if (raw && typeof raw === 'object' && !Array.isArray(raw) && raw.may_be_missing !== undefined && typeof raw.may_be_missing !== 'boolean') {
      out.push(`${where}: field ${name} has may_be_missing ${JSON.stringify(raw.may_be_missing)}; use true or false`);
    }
  }
  const checks = message && message.checks;
  if (checks !== undefined && !(Array.isArray(checks) && checks.every((c) => typeof c === 'string'))) {
    out.push(`${where}: "checks" must be a list of expressions`);
  } else {
    for (const c of checks || []) {
      try { parse(c); } catch (e) { out.push(`${where}: check "${c}": ${e.message}`); }
    }
  }
  return out;
}

// the protocol payload of a message with fields (null: keep the default "content: String")
function payloadOf(message, { escapeKeywords = true } = {}) {
  const f = fieldsOf(message);
  if (!f) return null;
  const names = new Set(Object.keys(f));
  return [...Object.entries(f).map(([n, s]) => {
    // Protocol binders are not JSON keys; escape keywords without changing the runtime schema.
    if (escapeKeywords && SCRIBBLE_KEYWORDS.has(n)) {
      do { n += '_'; } while (names.has(n));
      names.add(n);
    }
    return `${n}: ${isWords(s.type) ? 'String' : SCRIBBLE[s.type]}`;
  }), 'note: String'].join(', ');
}

// ---------------------------------------------------------------- values

const ISO = /^\d{4}-\d{2}-\d{2}$/;
// an amount written as an object ({"amount": 180, "currency": "EUR"}) is its amount, as "180 EUR" is: models
// often answer a Money field so, and refusing it cost a whole call each time
const AMOUNT_KEYS = ['amount', 'value'];
const amountOf = (v) => {
  const keys = Object.keys(v);
  const k = keys.filter((x) => AMOUNT_KEYS.includes(x));
  return k.length === 1 && keys.every((x) => k.includes(x) || /^(currency|unit)$/.test(x)) ? v[k[0]] : undefined;
};
function parseNumber(v) {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (v && typeof v === 'object' && !Array.isArray(v)) { const a = amountOf(v); return a === undefined || typeof a === 'object' ? null : parseNumber(a); }
  const s = String(v ?? '').trim().replace(/^(USD|EUR|GBP|\$|€|£)\s*/i, '').replace(/\s*(USD|EUR|GBP|credits?)$/i, '').replace(/,(?=\d{3}\b)/g, '');
  return s !== '' && Number.isFinite(Number(s)) ? Number(s) : null;
}

// does a value fit a field type? null, or the reason it does not
function typeProblem(type, v) {
  if (v === undefined || v === null || v === '') return 'missing';
  if (isWords(type)) return type.includes(String(v)) ? null : `must be ${typeName(type)}`;
  if (type === 'Money' || type === 'Number') return parseNumber(v) === null ? 'must be a number' : null;
  if (type === 'Int') return Number.isInteger(parseNumber(v)) ? null : 'must be a whole number';
  if (type === 'Date') return ISO.test(String(v).trim()) ? null : 'must be a date written YYYY-MM-DD';
  if (type === 'Bool') return typeof v === 'boolean' || /^(true|false)$/i.test(String(v)) ? null : 'must be true or false';
  return null;
}

// a payload as an object (a JSON text, or already an object), else null
function objectOf(payload) {
  if (payload && typeof payload === 'object') return payload;
  try {
    const v = JSON.parse(String(payload || ''));
    return v && typeof v === 'object' && !Array.isArray(v) ? v : null;
  } catch (e) { return null; }
}

// ---------------------------------------------------------------- sources

const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december'];
const NUMS = /(?<![A-Za-z0-9-])\$?\d[\d,]*(?:\.\d+)?(?![\d-])/g;
// the numbers of a text (thousands separators dropped; "USD6,800" counts as 6800)
function numbersIn(text) {
  const out = new Set();
  for (const m of String(text || '').replace(/\b(USD|EUR|GBP|CHF|JPY)(?=\d)/g, '$1 ').matchAll(NUMS)) {
    const n = parseNumber(m[0].replace(/^\$/, '').replace(/,/g, ''));
    if (n !== null) out.add(n);
  }
  return out;
}
// the dates of a text: full dates as "YYYY-MM-DD", and dates written without a year as "MM-DD"
// (ISO, "13 March 2026", "March 13, 2026", "Mar 13", "13/03/2026" read both ways)
function datesIn(text) {
  const t = String(text || '');
  const out = new Set();
  for (const m of t.matchAll(/\b(\d{4})-(\d{2})-(\d{2})\b/g)) out.add(m[0]);
  const mon = `${MONTHS.join('|')}|${MONTHS.map((x) => x.slice(0, 3)).join('|')}`;
  const monthOf = (w) => { const k = w.toLowerCase().slice(0, 3); return MONTHS.findIndex((x) => x.startsWith(k)) + 1; };
  const dm = new RegExp(`\\b(\\d{1,2})(?:st|nd|rd|th)?\\s+(${mon})\\.?(?:,?\\s+(\\d{4}))?\\b`, 'gi');
  const md = new RegExp(`\\b(${mon})\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:,?\\s+(\\d{4}))?\\b`, 'gi');
  const add = (d, m, y) => {
    if (m < 1 || m > 12 || d < 1 || d > 31) return;
    const md2 = `${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    out.add(y ? `${y}-${md2}` : md2);
  };
  for (const m of t.matchAll(dm)) add(Number(m[1]), monthOf(m[2]), m[3]);
  for (const m of t.matchAll(md)) add(Number(m[2]), monthOf(m[1]), m[3]);
  for (const m of t.matchAll(/\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b/g)) { add(Number(m[1]), Number(m[2]), m[3]); add(Number(m[2]), Number(m[1]), m[3]); }
  return out;
}

const close = (a, b) => Math.abs(a - b) < 0.005 + 1e-9 * Math.abs(b);
// x is in the set, or a sum / difference / product of two, or a sum of three of its numbers
// x is one of the numbers, a difference of two, or a sum of any of them plus at most one product of
// two (a total of line items, quantity x price plus delivery). Sums are worked out in cents, capped
// so that a long text cannot make every figure reachable.
const SUMS_CAP = 200000;
const MAX_TERMS = 6;
// the sums of at most MAX_TERMS different numbers of the set (each used once), in cents
function subsetSums(nums) {
  let best = new Map([[0, 0]]);                // sum -> fewest numbers that make it
  for (const v of nums) {
    const c = Math.round(v * 100);
    const next = new Map(best);
    for (const [r, k] of best) {
      if (k >= MAX_TERMS) continue;
      const prev = next.get(r + c);
      if (prev === undefined || prev > k + 1) next.set(r + c, k + 1);
    }
    if (next.size > SUMS_CAP) break;
    best = next;
  }
  return new Set(best.keys());
}
// A figure that appears as such anywhere in the text is always backed, however long the text; the
// search for sums, differences and products runs over the first MAX_NUMBERS distinct figures.
const MAX_NUMBERS = 120;
function derivable(x0, set) {
  const x = Math.abs(x0);                       // a credit note (-500) is backed by 500
  const all = [...new Set([...set].map(Math.abs))].filter((v) => v > 0);
  if (all.some((v) => close(v, x))) return true;
  const s = all.slice(0, MAX_NUMBERS);
  const cx = Math.round(x * 100);
  const sums = subsetSums(s);
  if (sums.has(cx)) return true;
  for (let i = 0; i < s.length; i++) {
    for (let j = i; j < s.length; j++) {
      if (close(Math.abs(s[i] - s[j]), x)) return true;
      const p = Math.round(s[i] * s[j] * 100);
      if (p <= cx && sums.has(cx - p)) return true;
    }
  }
  return false;
}

// x is a ratio or a percentage of figures: a sum of figures divided by one figure or a sum of two (a
// debt-to-income ratio 3200 / 8000 = 40%, or 3200 / (8000 + 1000) = 35.6%; a margin, a growth rate), within the
// precision x is written with (35.6 for 35.555...).
// Without it the gate refused every honest ratio: the RiskAnalyst of loan_underwriting stopped the run
// BLOCKED rather than send a DTI the check would accept
function quotient(x0, set, decimals) {
  const x = Math.abs(x0);
  if (!(x > 0)) return false;
  const tol = 0.5 * 10 ** -Math.min(decimals, 6) + 1e-9;
  const s = [...new Set([...set].map(Math.abs))].filter((v) => v > 0).slice(0, MAX_NUMBERS);
  const sums = [...subsetSums(s)].filter((c) => c > 0).sort((a, b) => a - b);
  const anyIn = (lo, hi) => {                   // a sum (in cents) in [lo, hi]
    let a = 0; let b = sums.length;
    while (a < b) { const m = (a + b) >> 1; if (sums[m] < lo) a = m + 1; else b = m; }
    return a < sums.length && sums[a] <= hi;
  };
  const denominators = new Set(s);
  for (let i = 0; i < s.length; i++) for (let j = i + 1; j < s.length; j++) denominators.add(s[i] + s[j]);
  for (const d of denominators) {
    for (const scale of [1, 100]) {             // a ratio, or a percentage
      const lo = Math.ceil(((x - tol) * d * 100) / scale); const hi = Math.floor(((x + tol) * d * 100) / scale);
      if (hi >= lo && anyIn(lo, hi)) return true;
    }
  }
  return false;
}
const decimalsOf = (value) => { const m = String(value).replace(/,/g, '').match(/\.(\d+)/); return m ? m[1].length : 0; };

// Is a field value backed by its source? null, or the reason it is not.
//   material: the text of the sender's material; received: the texts of what it received
function sourceProblem(spec, value, { material = '', received = '' } = {}) {
  if (spec.source === 'decided') return null;
  if (spec.type === 'Date') {
    const v = String(value).trim();
    const ok = (t) => { const d = datesIn(t); return d.has(v) || d.has(v.slice(5)); };   // MM-DD only for dates written without a year
    if (ok(material) || (spec.source === 'received' && ok(received))) return null;
    return spec.source === 'material' ? 'is not a date in your material' : 'is not a date in your material or in the messages you received';
  }
  if (!NUMERIC.has(spec.type)) {
    const literal = String(value).trim().replace(/\s+/g, ' ').toLowerCase();
    const escaped = literal.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const pattern = new RegExp(`(?<![a-z0-9_])${escaped}(?![a-z0-9_])`, 'i');
    const inText = (text) => literal !== '' && pattern.test(String(text).replace(/\s+/g, ' '));
    if (inText(material) || (spec.source === 'received' && inText(received))) return null;
    return spec.source === 'material' ? 'is not a value in your material'
      : 'is not a value in your material or in the messages you received';
  }
  const n = parseNumber(value);
  if (n === null) return null;                     // the type check reports it
  if (spec.source === 'material') {
    return derivable(n, numbersIn(material)) ? null : 'is not a figure in your material, nor a sum of its figures';
  }
  const held = new Set([...numbersIn(material), ...numbersIn(received)]);
  return derivable(n, held) || quotient(n, held, decimalsOf(value)) ? null
    : 'is not a figure in your material or the messages you received, nor a sum, difference, product or ratio of them';
}

// ---------------------------------------------------------------- expressions
// value := number | 'text' | "text" | true | false | Label.field ; operators: + - * / ,
// comparisons > >= < <= == != , and, or, not, parentheses. Dates (YYYY-MM-DD text) compare as text.

function tokens(src) {
  const out = []; const s = String(src); let i = 0;
  const re = /\s*(?:(\d+(?:\.\d+)?)|('[^']*'|"[^"]*")|([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)|(>=|<=|==|!=|>|<|\+|-|\*|\/|\(|\)))/y;
  while (i < s.length) {
    if (/^\s*$/.test(s.slice(i))) break;
    re.lastIndex = i;
    const m = re.exec(s);
    if (!m) throw new Error(`cannot read "${s.slice(i).trim().slice(0, 20)}"`);
    i = re.lastIndex;
    if (m[1]) out.push({ k: 'num', v: Number(m[1]) });
    else if (m[2]) out.push({ k: 'str', v: m[2].slice(1, -1) });
    else if (m[3]) {
      const w = m[3];
      if (/^(and|or|not)$/i.test(w)) out.push({ k: 'op', v: w.toLowerCase() });
      else if (/^(true|false)$/i.test(w)) out.push({ k: 'bool', v: w.toLowerCase() === 'true' });
      else if (w.includes('.')) out.push({ k: 'ref', v: w });
      else throw new Error(`"${w}" is not a value; refer to a field as Label.field`);
    } else out.push({ k: 'op', v: m[4] });
  }
  return out;
}

// the parsed expression tree; throws with the reason
function parse(src) {
  const t = tokens(src); let p = 0;
  const peek = () => t[p]; const take = () => t[p++];
  const isOp = (v) => peek() && peek().k === 'op' && peek().v === v;
  function or() { let a = and(); while (isOp('or')) { take(); a = { op: 'or', a, b: and() }; } return a; }
  function and() { let a = not(); while (isOp('and')) { take(); a = { op: 'and', a, b: not() }; } return a; }
  function not() { if (isOp('not')) { take(); return { op: 'not', a: not() }; } return cmp(); }
  function cmp() {
    const a = sum();
    if (peek() && peek().k === 'op' && ['>', '>=', '<', '<=', '==', '!='].includes(peek().v)) return { op: take().v, a, b: sum() };
    return a;
  }
  function sum() { let a = prod(); while (isOp('+') || isOp('-')) { const o = take().v; a = { op: o, a, b: prod() }; } return a; }
  function prod() { let a = atom(); while (isOp('*') || isOp('/')) { const o = take().v; a = { op: o, a, b: atom() }; } return a; }
  function atom() {
    const x = take();
    if (!x) throw new Error('the expression ends too early');
    if (x.k === 'op' && x.v === '(') { const e = or(); if (!isOp(')')) throw new Error('a ")" is missing'); take(); return e; }
    if (x.k === 'op' && x.v === '-') return { op: 'neg', a: atom() };
    if (x.k === 'op') throw new Error(`unexpected "${x.v}"`);
    return x;
  }
  const e = or();
  if (p < t.length) throw new Error(`unexpected "${t[p].v}"`);
  return e;
}

// A counted condition reads Label.times_sent: how many times the message Label was sent so far in the
// run, counted by the program from its ledger (a branch notice sent to several roles counts once per copy);
// a label of the protocol not sent yet counts 0
const TIMES_SENT = 'times_sent';
function timesSent(log, labels = []) {
  const out = {};
  for (const l of labels) out[`${l}.${TIMES_SENT}`] = 0;
  for (const e of log || []) if (e.kind === 'send') out[`${e.label}.${TIMES_SENT}`] = (out[`${e.label}.${TIMES_SENT}`] || 0) + 1;
  return out;
}

// the Label.field references of an expression
function refsOf(src) {
  const out = [];
  (function walk(n) { if (!n) return; if (n.k === 'ref') out.push(n.v); walk(n.a); walk(n.b); })(parse(src));
  return out;
}

// evaluate with values { 'Label.field': value }: true / false, or undefined when a value is missing
function evaluate(src, values) {
  const U = undefined;
  const val = (n) => {
    if (n.k === 'num' || n.k === 'str' || n.k === 'bool') return n.v;
    if (n.k === 'ref') {
      const v = values[n.v];
      if (isMissing(v)) return U;                  // "not supplied" leaves a condition open
      if (typeof v === 'boolean') return v;
      if (/^(true|false)$/i.test(String(v).trim())) return String(v).trim().toLowerCase() === 'true';
      const num = parseNumber(v);
      return num !== null && !ISO.test(String(v)) ? num : String(v);
    }
    const a = n.a === undefined ? U : val(n.a);
    if (n.op === 'not') return a === U ? U : !a;
    if (n.op === 'neg') return a === U ? U : -a;
    if (n.op === 'and') { const b = val(n.b); return a === false || b === false ? false : a === U || b === U ? U : Boolean(a && b); }
    if (n.op === 'or') { const b = val(n.b); return a === true || b === true ? true : a === U || b === U ? U : Boolean(a || b); }
    const b = val(n.b);
    if (a === U || b === U) return U;
    switch (n.op) {
      case '+': return a + b; case '-': return a - b; case '*': return a * b; case '/': return b === 0 ? U : a / b;
      case '>': return a > b; case '>=': return a >= b; case '<': return a < b; case '<=': return a <= b;
      case '==': return typeof a === 'number' && typeof b === 'number' ? close(a, b) : String(a) === String(b);
      case '!=': return typeof a === 'number' && typeof b === 'number' ? !close(a, b) : String(a) !== String(b);
      default: return U;
    }
  };
  const r = val(parse(src));
  return r === U ? U : Boolean(r);
}

// a text a role gives as the reason for a stop: does it rest on the real-world date? The words
// "today", "current date", "as of now", or today's / yesterday's date when that date is not one of the
// role's own facts (known: the text of its material and messages)
function usesRealDate(text, known = '', now = new Date()) {
  const t = String(text || '');
  if (/\btoday\b|\bcurrent date\b|\bas of now\b|\bthe date now\b/i.test(t) && !/\btoday\b|\bcurrent date\b/i.test(String(known))) return true;
  const facts = datesIn(known);
  return [0, 1].some((back) => {
    const d = new Date(now.getTime() - back * 86400000).toISOString().slice(0, 10);
    return datesIn(t).has(d) && !facts.has(d) && !facts.has(d.slice(5));
  });
}

// A stored workflow fits a new run's case material only when every field its messages fill from the
// sender's material is something that material talks about: at least one word of the field's name
// (other than generic ones such as "amount") appears in the sender's material. A workflow drafted for
// another scenario names fields the new material does not have (a "settlement_amount" where the new
// customer holds an order, an authorization and a request), and reusing it makes the receiving role
// treat the missing field as a gap.
// Returns the misfits [{from, label, field}]; [] when every such field fits or the sender has no brief.
const GENERIC = new Set(['amount', 'total', 'value', 'number', 'figure', 'count', 'sum', 'date', 'id', 'note', 'text',
  'info', 'detail', 'details', 'data', 'usd', 'eur', 'money', 'price', 'qty', 'quantity', 'new', 'old', 'final',
  // words of a measure, not of what is measured: "mortgage_payment" against "monthly debt payments: car loan ..."
  // matched on "payment", and a stored workflow for another applicant was reused
  'payment', 'payments', 'monthly', 'annual', 'yearly', 'weekly', 'daily', 'fee', 'fees', 'cost', 'costs', 'rate',
  'percent', 'pct', 'balance',
  'entry', 'item', 'record']); // collection structure, not a business fact; value provenance is still checked at runtime
const fieldWords = (name) => String(name).replace(/([a-z])([A-Z])/g, '$1_$2').toLowerCase().split(/[^a-z0-9]+/)
  .filter((w) => w.length > 1 && !GENERIC.has(w));
const sameWord = (a, b) => a === b || (a.length >= 5 && b.length >= 5 && a.slice(0, 6) === b.slice(0, 6));
function materialMisfits(workflow, briefs) {
  const out = [];
  if (!workflow || !briefs || typeof briefs !== 'object') return out;
  const shared = typeof briefs._shared === 'string' ? briefs._shared : '';
  const materialWords = (role) => {
    const b = briefs[role];
    if (b === undefined) return null;
    const text = `${b && typeof b === 'object' ? (b.material || '') : String(b || '')}\n${shared}`;
    return text.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  };
  const walk = (steps) => {
    for (const step of Array.isArray(steps) ? steps : []) {
      if (!step || typeof step !== 'object') continue;
      const m = step.message;
      if (m && typeof m === 'object') {
        const words = materialWords(m.from);
        for (const [name, spec] of Object.entries(fieldsOf(m) || {})) {
          if (spec.source !== 'material' || !words) continue;
          const own = fieldWords(name);
          if (own.length && !own.some((w) => words.some((x) => sameWord(w, x)))) out.push({ from: m.from, label: m.label, field: name });
        }
        walk(m.not_yet);
      }
      if (step.decision && typeof step.decision === 'object') {
        for (const b of step.decision.branches || []) walk(b && b.steps);
        walk(step.decision.not_decided);
      }
      if (step.loop && typeof step.loop === 'object') walk(step.loop.steps);
    }
  };
  walk(workflow.steps);
  return out;
}

// Every fact a decision rests on is a typed field with a conflict check (the skill's rule, now checked by code, with the
// briefs): when a role's material holds dates or money amounts, some message it sends carries a field of that type from
// its material, with "conflict_check". Then the role must state one value for the fact from its material, so a role
// whose material gives two values (two incident dates) says so ("not yet") instead of passing the conflict on silently;
// with the conflict check on (STJP_REFEREE), the program checks it as well. Found in the long-case benchmark: a claim
// sent with no date field let two conflicting incident dates reach the fraud screening, and the claim was denied instead
// of held open. There is no exception: a role that judges decides on every fact it receives, so the designer cannot know
// which of them no decision rests on (a designer that set the date aside, "no decision in the intent rests on it", let
// the same conflict through). One field of each kind suffices; when the material agrees with itself it changes nothing.
const MONTH = '(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)';
const KINDS = {
  Date: new RegExp(`\\b\\d{4}-\\d{2}-\\d{2}\\b|\\b\\d{1,2}\\s+${MONTH}\\b|\\b${MONTH}\\s+\\d{1,2}\\b|\\b\\d{1,2}/\\d{1,2}/\\d{2,4}\\b`, 'gi'),
  Money: /(?:USD|EUR|GBP|CHF|JPY|\$|€|£)\s?\d[\d,.]*|\d[\d,.]*\s?(?:USD|EUR|GBP|CHF|JPY|dollars?|euros?|credits?)\b/gi,
};
function untypedMaterialFacts(workflow, briefs) {
  if (!workflow || !briefs || typeof briefs !== 'object') return [];
  const typed = new Map();                 // role -> kinds it sends from its material with a conflict check
  const sends = new Map();                 // role -> labels it sends
  (function walk(steps) {
    for (const st of Array.isArray(steps) ? steps : []) {
      if (!st || typeof st !== 'object') continue;
      const m = st.message;
      if (m && typeof m === 'object') {
        sends.set(m.from, [...new Set([...(sends.get(m.from) || []), m.label])]);
        for (const [, f] of Object.entries(fieldsOf(m) || {})) {
          if (f && f.source === 'material' && f.conflict_check && ['Date', 'Money'].includes(f.type)) {
            typed.set(m.from, new Set([...(typed.get(m.from) || []), f.type]));
          }
        }
        walk(m.not_yet);
      }
      if (st.decision && typeof st.decision === 'object') { for (const b of st.decision.branches || []) walk(b && b.steps); walk(st.decision.not_decided); }
      if (st.loop && typeof st.loop === 'object') walk(st.loop.steps);
    }
  }(workflow.steps));
  const out = [];
  for (const [role, b] of Object.entries(briefs)) {
    if (role === '_shared' || !sends.has(role)) continue;
    const text = b && typeof b === 'object' ? String(b.material || '') : String(b || '');
    for (const [kind, re] of Object.entries(KINDS)) {
      const found = [...new Set(text.match(re) || [])];
      if (!found.length || (typed.get(role) || new Set()).has(kind)) continue;
      const field = kind === 'Date' ? '"<the_date>": {"type": "Date", "source": "material", "conflict_check": "<which date, in words>"}'
        : '"<the_amount>": {"type": "Money", "source": "material", "conflict_check": "<which amount, in words>"}';
      out.push(`${role}'s material holds ${kind === 'Date' ? 'dates' : 'money amounts'} (${found.slice(0, 4).join(', ')}), but no ` +
        `message ${role} sends carries a ${kind} field from its material with a conflict check. A fact a decision rests on ` +
        `must be such a field, so that two values for it are caught before anyone decides on them: add ${field} to the ` +
        `message that brings it into the process (one of ${sends.get(role).join(', ')}). The roles that judge decide on ` +
        'every fact they receive, so this holds even when no rule of the intent names the value');
    }
  }
  return out;
}

// A per-item threshold of the intent ("revenue above $50,000 must be audited") applied to a total. Typed fields hold one
// value, which pushed the host to a field "total_revenue" and a branch "total_revenue > 50000": the threshold met the
// SUM of three entries (one "high" for all of them) instead of each entry.
// A (Label, field, N) is flagged when the field is named like a total, N is a number of the intent and no sentence of
// the intent holding N speaks of a total, the case material holds figures on both sides of N, and the field does not
// carry an "aggregate" override that quotes the intent (see quotesTotal). A free-worded reason is no override: in
// round 4 the host wrote "the intent classifies the quarter's total revenue", which the intent never says
// Returns [{label, field, threshold, sentence, below, above,
// override_refused?}], each (label, field, N) once.
const TOTAL_WORDS = new Set(['total', 'sum', 'aggregate', 'overall', 'combined']);
const SPEAKS_OF_TOTAL = /\b(total|totals|sum|combined|aggregate|aggregated|overall|altogether|in all)\b/i;
// e: an "aggregate" text counts only when it quotes the intent: a quoted passage ("..." or '...') or the whole text, of at
// least 3 words, that occurs in the intent (case and whitespace aside) and itself holds a word of a total. Returns null
// when it does, else why not.
const QUOTE_TOTAL = /\b(total|totals|sum|combined|aggregate|aggregated|overall|altogether|in all|whole|entire)\b/i;
const squash = (t) => String(t).replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"').replace(/\s+/g, ' ').trim().toLowerCase();
function quotesTotal(aggregate, intentText) {
  const intentSq = squash(intentText);
  const cands = [aggregate];
  for (const m of squash(aggregate).matchAll(/"([^"]+)"|(?<![a-z0-9])'(.+?)'(?![a-z0-9])/g)) cands.push(m[1] || m[2]);
  const quoted = cands.map((x) => squash(x).replace(/^["']|["']$/g, '')).filter((x) => x.split(' ').length >= 3 && intentSq.includes(x));
  if (!quoted.length) return 'it does not quote a passage of the intent (3 words or more, word for word)';
  return quoted.some((x) => QUOTE_TOTAL.test(x)) ? null : 'the passage it quotes does not speak of a total';
}
// every message of a workflow and every expression compared in it (branch "if", message "checks"), each with whether it
// sits inside a loop
function scanWorkflow(workflow) {
  const messages = []; const exprs = [];
  const walk = (steps, inLoop) => {
    for (const step of Array.isArray(steps) ? steps : []) {
      if (!step || typeof step !== 'object') continue;
      const m = step.message;
      if (m && typeof m === 'object') {
        messages.push(m);
        for (const c of Array.isArray(m.checks) ? m.checks : []) if (typeof c === 'string') exprs.push({ src: c, inLoop });
        walk(m.not_yet, inLoop);
      }
      if (step.decision && typeof step.decision === 'object') {
        for (const b of step.decision.branches || []) {
          if (b && typeof b.if === 'string') exprs.push({ src: b.if, inLoop });
          walk(b && b.steps, inLoop);
        }
        walk(step.decision.not_decided, inLoop);
      }
      if (step.loop && typeof step.loop === 'object') walk(step.loop.steps, true);
    }
  };
  walk(workflow && workflow.steps, false);
  return { messages, exprs };
}
// (ref, number) pairs compared in an expression, either side
const compared = (src) => {
  const pairs = [];
  let tree;
  try { tree = parse(src); } catch (e) { return pairs; }
  (function visit(n) {
    if (!n || typeof n !== 'object') return;
    if (['>', '>=', '<', '<=', '==', '!='].includes(n.op) && n.a && n.b) {
      if (n.a.k === 'ref' && n.b.k === 'num') pairs.push([n.a.v, n.b.v]);
      if (n.b.k === 'ref' && n.a.k === 'num') pairs.push([n.b.v, n.a.v]);
    }
    visit(n.a); visit(n.b);
  })(tree);
  return pairs;
};
const overridden = (messages, label, field, intentText) => messages.filter((m) => m.label === label)
  .map((m) => m.fields && m.fields[field]).filter((spec) => spec && typeof spec === 'object' && !Array.isArray(spec)
    && typeof spec.aggregate === 'string' && spec.aggregate.trim()).map((spec) => spec.aggregate.trim());

function aggregateThresholds(workflow, briefs, intentText) {
  const out = [];
  if (!workflow || !briefs || typeof briefs !== 'object' || !String(intentText || '').trim()) return out;
  const intentNums = numbersIn(intentText);
  const sentences = require('./intent').sentences(intentText);
  // the case material: every brief's material and "_shared"
  const texts = Object.entries(briefs).map(([role, b]) => (role === '_shared' ? b : b && typeof b === 'object' ? b.material : b))
    .filter((t) => typeof t === 'string');
  const figures = new Set();
  for (const t of texts) for (const n of numbersIn(t)) figures.add(n);
  // f: the material states a total itself (a figure with total / sum / subtotal / altogether within a few words of it,
  // on one line). Then the threshold is about that one total and the other figures (a quantity, a date) are not items:
  // procure_to_pay, "Estimated total cost: 12500 USD" with a budget threshold of 10000. In finance_report the material
  // lists separate entries and states no total; the host summed them
  const WORD = /\b(total|totals|sum|subtotal|altogether|in all|grand total)\b/i;
  const statesTotal = texts.some((t) => t.split(/\n/).some((line) => {
    for (const m of line.replace(/\b(USD|EUR|GBP|CHF|JPY)(?=\d)/g, '$1 ').matchAll(/\$?\d[\d,]*(?:\.\d+)?/g)) {
      const before = line.slice(0, m.index).split(/\s+/).filter(Boolean).slice(-4).join(' ');
      const after = line.slice(m.index + m[0].length).split(/\s+/).filter(Boolean).slice(0, 3).join(' ');
      if (WORD.test(before) || WORD.test(after)) return true;
    }
    return false;
  }));
  if (statesTotal) return out;
  const { messages, exprs: sites } = scanWorkflow(workflow);
  const exprs = sites.map((x) => x.src);
  const seen = new Set();
  for (const src of exprs) {
    for (const [ref, n] of compared(src)) {
      const [label, field] = ref.split('.');
      const key = `${label}.${field}|${n}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const words = String(field).replace(/([a-z])([A-Z])/g, '$1_$2').toLowerCase().split(/[^a-z0-9]+/);
      if (!words.some((w) => TOTAL_WORDS.has(w))) continue;                           // a
      if (!intentNums.has(n)) continue;                                               // b
      const holding = sentences.filter((x) => numbersIn(x).has(n));
      if (!holding.length || holding.some((x) => SPEAKS_OF_TOTAL.test(x))) continue;  // c
      // d: only figures comparable to N are items (a quantity, a year or a day of a date is not an amount of the same kind)
      const live = [...figures].filter((f) => f !== n && f >= n / 10 && f <= n * 10 && !(Number.isInteger(f) && f >= 1900 && f <= 2100));
      const above = live.find((f) => f > n); const below = live.find((f) => f < n);
      if (above === undefined || below === undefined) continue;                       // d
      const given = overridden(messages, label, field);
      const refused = given.map((g) => quotesTotal(g, intentText));
      if (given.length && refused.some((r) => r === null)) continue;                  // e
      out.push({ label, field, threshold: n, sentence: holding[0], below, above,
        ...(given.length ? { override_refused: `"aggregate": "${given[0]}" is not accepted: ${refused[0]}` } : {}) });
    }
  }
  return out;
}

// ------------------------------------------------ the decisive check, at run time (name-free)
// A name-based check is evaded by renaming the field ("revenue_amount" for "total_revenue", round 5). What does not change is
// the value: a rule of the intent for each item, decided once on the SUM of the items. The pairs ("Label.field", N) a
// run watches: compared with a money threshold N of the intent in a branch "if" or a message "checks" outside any loop, N in
// a sentence with a currency marker and no sentence holding N speaks of a total, the field not overridden by an "aggregate"
// that quotes the intent. Returns [{ref, threshold, sentence}].
const CURRENCY = /[$€£]|\b(USD|EUR|GBP|CHF)\b/;
function perItemThresholds(workflow, intentText) {
  const out = [];
  if (!workflow || !String(intentText || '').trim()) return out;
  const sentences = require('./intent').sentences(intentText);
  const { messages, exprs } = scanWorkflow(workflow);
  const seen = new Set();
  for (const { src, inLoop } of exprs) {
    if (inLoop) continue;
    for (const [ref, n] of compared(src)) {
      const [label, field] = ref.split('.');
      if (seen.has(`${ref}|${n}`)) continue;
      seen.add(`${ref}|${n}`);
      const holding = sentences.filter((x) => numbersIn(x).has(n));
      if (!holding.length || holding.some((x) => SPEAKS_OF_TOTAL.test(x)) || !holding.some((x) => CURRENCY.test(x))) continue;
      if (overridden(messages, label, field).some((g) => quotesTotal(g, intentText) === null)) continue;
      out.push({ ref, threshold: n, sentence: holding.find((x) => CURRENCY.test(x)) });
    }
  }
  return out;
}

// the items a value is the sum of: 2 or more figures of the text comparable to N (within [N/10, 10N], not a year), at least
// one above and one below N, when the value is itself no figure of the text. Brute force over at most 16 figures. Returns the
// items (in the order of the text) or null. `documents` is the case material of all roles; `text` is what the role holds.
function sumOfItems(value, n, text, documents = text) {
  const v = parseNumber(value);
  if (v === null) return null;
  const all = [...new Set([...numbersIn(text), ...numbersIn(documents)])];   // a downstream role may hold only the sum: the items are in the documents
  // literal only if a case document has it (every role's material, the shared facts): a value another role computed and sent on is no document
  if ([...numbersIn(documents)].some((f) => close(f, v))) return null;
  const items = all.filter((f) => f !== n && f >= n / 10 && f <= n * 10 && !(Number.isInteger(f) && f >= 1900 && f <= 2100)).slice(0, 16);
  for (let mask = 3; mask < 1 << items.length; mask++) {
    const pick = items.filter((_, i) => mask & (1 << i));
    if (pick.length < 2 || !pick.some((f) => f > n) || !pick.some((f) => f < n)) continue;
    if (close(pick.reduce((a, b) => a + b, 0), v)) return pick;
  }
  return null;
}

module.exports = { untypedMaterialFacts, MISSING, aggregateThresholds, perItemThresholds, sumOfItems, materialMisfits, NUMERIC, TIMES_SENT, timesSent, datesIn, derivable, evaluate, fieldsOf, isMissing, isNotSupplied, isWords, numbersIn, objectOf,
  parse, parseNumber, payloadOf, problems, refsOf, sourceProblem, typeName, typeProblem, usesRealDate };
