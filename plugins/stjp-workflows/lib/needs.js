'use strict';
// Information needs: a role that checks, reviews or acts on a document another role wrote must hold
// that document's content when it acts, not only have heard that it exists. By code, with no LLM.
//
//   1. The needs. "The Tester checks the code against the plan" (the intent), "every case in the plan
//      is handled" (the Reviewer's brief): the Tester and the Reviewer need the plan. A need is a role
//      and the head noun of a message label ("plan" for Plan, "code" for Code, FixedCode, TestedCode)
//      that some other role sends. It is found in the intent's clauses where the role is the subject
//      and the noun follows "against", "according to", "in line with", "based on", "per", ... the; in a
//      role's brief also after "in the" and before "says", "describes", "states", "lists", ...
//      The workflow may add needs ("needs": [{"role", "of"}]) and set aside a found one with its reason
//      ("not_needs": [{"role", "of", "reason"}]).
//   2. Holding. A role holds a noun once it received a message whose label has that head, or a message
//      that "carries" such a label (the program attaches the carried message word for word), or sent one.
//   3. The check. On every path, every message the role sends holds each of its needs, except a message
//      to a role that sends that noun (asking for it). A message's "carries" must name labels its
//      sender holds on every path to it.
// The heldness of the "heard of" rules (compile.js) is weaker: a role has heard of a plan once it
// received the code the Coder wrote from it; it has not seen the plan.

const kindOf = (s) => (s && typeof s === 'object' ? ['message', 'decision', 'loop', 'repeat', 'work'].find((k) => k in s) : null);
const stem = (w) => (w.length > 4 && w.endsWith('ies') ? `${w.slice(0, -3)}y`
  : w.length > 3 && w.endsWith('s') && !w.endsWith('ss') ? w.slice(0, -1) : w);
// the head noun of a label: its last word, lower case (TestedCode -> code, Plan -> plan)
const headOf = (label) => {
  const parts = String(label || '').replace(/([a-z0-9])([A-Z])/g, '$1 $2').split(/[^A-Za-z0-9]+/).filter(Boolean);
  return parts.length ? stem(parts[parts.length - 1].toLowerCase()) : '';
};

// prepositions after which "the <noun>" is what a role works against
const STRONG = String.raw`against|according\s+to|as\s+(?:described|stated|set\s+out|given|specified)\s+in|in\s+line\s+with|` +
  String.raw`in\s+accordance\s+with|consistent\s+with|based\s+on|compared\s+(?:with|to)|per`;
const WEAK = String.raw`in|from|with`;          // briefs only: "every case in the plan"
const DET = String.raw`(?:the|its|their)`;
const PHRASE = String.raw`((?:[A-Za-z]+\s+){0,2}[A-Za-z]+)`;
const VERBS = String.raw`says|say|describes|describe|states|state|lists|list|specifies|specify|requires|require|gives|give|defines|define`;
const STOPWORD = new Set(['is', 'are', 'was', 'and', 'or', 'but', 'to', 'for', 'that', 'which', 'case', 'by', 'as', 'it', 'if', 'of']);
// the words of the noun phrase that starts a match: up to three words, ending at a stop word
function phraseWords(text) {
  const out = [];
  for (const w of String(text).toLowerCase().split(/\s+/)) {
    if (!w || STOPWORD.has(w) || out.length >= 3) break;
    out.push(stem(w));
  }
  return out;
}

// the nouns a text refers to as a source: [{ noun-words, index }]
function references(text, { brief = false } = {}) {
  const found = [];
  const add = (re) => { for (const m of String(text).matchAll(re)) found.push({ words: phraseWords(m[1]), index: m.index }); };
  add(new RegExp(String.raw`\b(?:${STRONG}${brief ? `|${WEAK}` : ''})\s+${DET}\s+${PHRASE}`, 'gi'));
  if (brief) {
    for (const m of String(text).matchAll(new RegExp(String.raw`\b${DET}\s+([A-Za-z]+)\s+(?:${VERBS})\b`, 'gi'))) {
      found.push({ words: [stem(m[1].toLowerCase())], index: m.index });
    }
  }
  return found;
}

// the labels of a workflow: label -> { head, senders }
function labelsOf(steps, out = new Map()) {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'message') {
      const m = s.message;
      const e = out.get(m.label) || { head: headOf(m.label), senders: new Set() };
      e.senders.add(m.from);
      out.set(m.label, e);
      labelsOf(m.not_yet, out);
    } else if (k === 'decision') {
      for (const b of s.decision.branches || []) labelsOf(b.steps, out);
      labelsOf(s.decision.not_decided, out);
    } else if (k === 'loop') labelsOf(s.loop.steps, out);
  }
  return out;
}

const roleNames = (workflow) => {
  const out = new Set();
  (function walk(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') { out.add(s.message.from); out.add(s.message.to); walk(s.message.not_yet); }
      else if (k === 'decision') { out.add(s.decision.by); (s.decision.branches || []).forEach((b) => walk(b.steps)); walk(s.decision.not_decided); }
      else if (k === 'loop') walk(s.loop.steps);
      else if (k === 'work') out.add(s.work.by);
    }
  }(workflow && workflow.steps));
  return [...out].filter(Boolean);
};

// the needs of a workflow for an intent and briefs: [{ role, noun, from }] (from: the words that show it)
function needsOf(workflow, intentText = null, briefs = null) {
  const labels = labelsOf(workflow && workflow.steps);
  const heads = new Map();                       // head -> the roles that send a label with that head
  for (const e of labels.values()) {
    if (!e.head) continue;
    heads.set(e.head, new Set([...(heads.get(e.head) || []), ...e.senders]));
  }
  const roles = roleNames(workflow);
  const out = new Map();
  const add = (role, words, from) => {
    const noun = words.find((w) => heads.has(w));
    if (!noun || !roles.includes(role) || heads.get(noun).has(role)) return;   // not a document, or its own
    const key = `${role} ${noun}`;
    if (!out.has(key)) out.set(key, { role, noun, from });
  };
  // the intent: a clause whose subject (the last role named before the reference) works against a document
  if (intentText) {
    const intent = require('./intent');
    const names = new RegExp(String.raw`\b(${roles.map((r) => r.replace(/[^A-Za-z0-9]/g, '')).join('|')})\b`, 'g');
    for (const sentence of intent.sentences(intentText)) {
      for (const clause of sentence.split(/;\s+|:\s+/)) {
        for (const ref of references(clause)) {
          const before = [...clause.slice(0, ref.index).matchAll(names)].map((m) => m[1]);
          if (before.length) add(before[before.length - 1], ref.words, clause.trim());
        }
      }
    }
  }
  // the briefs: the role whose brief it is
  for (const [role, b] of Object.entries(briefs || {})) {
    if (role === '_shared' || !b) continue;
    const text = typeof b === 'string' ? b : [b.goal, b.rules, b.material].filter(Boolean).join(' ');
    for (const ref of references(text, { brief: true })) add(role, ref.words, `${role}'s brief`);
  }
  for (const n of Array.isArray(workflow && workflow.needs) ? workflow.needs : []) {
    if (n && n.role && n.of) add(n.role, [headOf(n.of), stem(String(n.of).toLowerCase())], 'the workflow\'s "needs"');
  }
  const set = (Array.isArray(workflow && workflow.not_needs) ? workflow.not_needs : [])
    .filter((n) => n && n.role && n.of && String(n.reason || '').trim())
    .map((n) => `${n.role} ${headOf(n.of)}`);
  return [...out.values()].filter((n) => !set.includes(`${n.role} ${n.noun}`));
}

// walk every path: at each message, what each role holds (the heads it received, carried or sent)
function check(workflow, intentText = null, briefs = null) {
  const needs = needsOf(workflow, intentText, briefs);
  const labels = labelsOf(workflow && workflow.steps);
  const producers = new Map();
  for (const e of labels.values()) producers.set(e.head, new Set([...(producers.get(e.head) || []), ...e.senders]));
  const problems = [];
  const seen = new Set();
  const missing = new Map();          // "role noun" -> { need, sends, path (the first one found) }
  const hold = (st, role, heads) => { const out = new Map(st); out.set(role, new Set([...(st.get(role) || []), ...heads])); return out; };
  function flow(list, st, path) {
    for (const s of Array.isArray(list) ? list : []) {
      const k = kindOf(s);
      if (k === 'message') {
        const m = s.message;
        const mine = st.get(m.from) || new Set();
        const carries = Array.isArray(m.carries) ? m.carries : [];
        for (const c of carries) {
          const key = `carry ${m.from} ${m.label} ${c}`;
          if (!mine.has(headOf(c)) && !seen.has(key)) {
            seen.add(key);
            problems.push(`${m.from} -> ${m.to}: ${m.label} carries ${c}, but ${m.from} has not received ${c} on the path ` +
              `${[...path, `${m.from} -> ${m.to}: ${m.label}`].join(', ')}. A message can carry only what its sender holds`);
          }
        }
        for (const n of needs.filter((x) => x.role === m.from)) {
          const asking = (producers.get(n.noun) || new Set()).has(m.to);
          if (asking || mine.has(n.noun)) continue;
          const key = `${n.role} ${n.noun}`;
          if (!missing.has(key)) missing.set(key, { need: n, sends: new Set(), path: [...path, `${m.from} -> ${m.to}: ${m.label}`] });
          missing.get(key).sends.add(m.label);
        }
        const got = [headOf(m.label), ...carries.map(headOf)];
        st = hold(hold(st, m.from, [headOf(m.label)]), m.to, got);
        path = [...path, `${m.from} -> ${m.to}: ${m.label}`];
      } else if (k === 'decision') {
        for (const b of s.decision.branches || []) flow(b.steps, st, path);
        return null;                      // spread() put what follows a decision at the end of each branch
      } else if (k === 'loop') {
        return flow(s.loop.steps, st, path);
      } else if (k === 'repeat') return null;   // a role holds at least as much in a later round
    }
    return st;
  }
  // steps after a decision follow every branch: append them to each branch
  flow(spread(workflow && workflow.steps), new Map(), []);
  for (const { need: n, sends, path } of missing.values()) {
    const givers = [...labels].filter(([, e]) => e.head === n.noun).map(([l]) => l);
    problems.push(`${n.role} needs the ${n.noun} (${n.from === `${n.role}'s brief` ? n.from : n.from.startsWith('the workflow') ? n.from
      : `the intent: "${n.from.slice(0, 160)}"`}), but sends ${[...sends].join(', ')} without having received ${givers.join(' or ')}, ` +
      `for example on the path ${path.join(', ')}. Give a message ${n.role} receives before it "carries": ["${givers[0]}"] (the ` +
      `program attaches that message word for word, so no role copies it), or send ${givers[0]} to ${n.role}. If ${n.role} does ` +
      `not need it, list it in "not_needs": [{"role": "${n.role}", "of": "${givers[0]}", "reason": "..."}]`);
  }
  return { needs, problems };
}

// every path written out to its end: the steps after a decision or a loop go at the end of each of its
// branches that does not repeat (a loop's body is walked once; a later round holds at least as much)
function spread(steps, tail = []) {
  const list = Array.isArray(steps) ? steps : [];
  for (let i = 0; i < list.length; i++) {
    const s = list[i];
    const k = kindOf(s);
    const rest = [...list.slice(i + 1), ...tail];
    if (k === 'decision') {
      return [...list.slice(0, i), { decision: { ...s.decision, branches: (s.decision.branches || [])
        .map((b) => ({ ...b, steps: spread(b.steps, rest) })) } }];
    }
    if (k === 'loop') return [...list.slice(0, i), { loop: { ...s.loop, steps: spread(s.loop.steps, rest) } }];
    if (k === 'repeat') return list.slice(0, i + 1);
  }
  return [...list, ...tail];
}

// what the program attaches: "From>To>Label" -> [carried label, ...]
function carriesOf(workflow) {
  const out = {};
  (function walk(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') {
        const m = s.message;
        if (Array.isArray(m.carries) && m.carries.length) out[`${m.from}>${m.to}>${m.label}`] = m.carries.map(String);
        walk(m.not_yet);
      } else if (k === 'decision') { (s.decision.branches || []).forEach((b) => walk(b.steps)); walk(s.decision.not_decided); }
      else if (k === 'loop') walk(s.loop.steps);
    }
  }(workflow && workflow.steps));
  return out;
}

module.exports = { carriesOf, check, headOf, needsOf, references };
