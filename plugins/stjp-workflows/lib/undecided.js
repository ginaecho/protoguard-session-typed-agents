'use strict';
// The Undecided branch: a way out of every choice, added to a protocol in code (no LLM).
//
// For each `choice at R { ... } or { ... }` it appends one more branch,
//     } or {
//       Undecided(reason: String) from R to A;
//       Undecided(reason: String) from A to B;
//     }
// that tells every role taking part in the choice that the session ends undecided. nuScr
// merges a role's branches only when the role hears first from the same sender in each
// branch, so the message is relayed along the path each role normally learns the branch
// from (R -> A -> B above), not broadcast by R. The result is validated by nuScr again
// before it is used; a choice whose relay path cannot be found is left without the branch.
// Each choice gets its own label (Undecided, Undecided2, ...), but copies of the same choice
// share one, because nuScr requires a role's copies to stay identical.

const LABEL = 'Undecided';

// comments become spaces, so offsets in the masked text are offsets in the source
const mask = (source) => source.replace(/\/\/[^\n]*|\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ' '));

const TOKENS = [
  ['choice', /choice\s+at\s+(\w+)\s*\{/y],
  ['or', /\}\s*or\s*\{/y],
  ['rec', /rec\s+(\w+)\s*\{/y],
  ['continue', /continue\s+(\w+)\s*;/y],
  ['msg', /(\w+)\s*\([^)]*\)\s*from\s+(\w+)\s+to\s+([\w\s,]+?)\s*;/y],
  ['close', /\}/y],
];

// parse the block that starts at text[pos]; returns { items, end } where end is the '}' offset
// `loops` holds the enclosing recs, innermost last: `continue X` goes to the nearest rec X
function parseBlock(text, pos, loops = []) {
  const items = [];
  for (;;) {
    pos = skipSpace(text, pos);
    if (pos >= text.length) throw new Error('unexpected end of protocol');
    const [kind, m] = match(text, pos);
    if (kind === 'close') return { items, end: pos };
    if (kind === 'or') return { items, end: pos };          // the caller handles the next branch
    pos += m[0].length;
    if (kind === 'msg') {
      for (const to of m[3].split(',').map((r) => r.trim()).filter(Boolean)) items.push({ kind, label: m[1], from: m[2], to });
    } else if (kind === 'continue') {
      items.push({ kind, rec: [...loops].reverse().find((r) => r.name === m[1]) });
    } else if (kind === 'rec') {
      const rec = { kind, name: m[1], body: [] };
      const body = parseBlock(text, pos, [...loops, rec]);
      rec.body = body.items;
      items.push(rec);
      pos = body.end + 1;
    } else {                                                 // choice
      const choice = { kind, at: m[1], branches: [], start: pos - m[0].length };
      for (;;) {
        const branch = parseBlock(text, pos, loops);
        choice.branches.push(branch.items);
        const [next, nm] = match(text, branch.end);
        if (next === 'or') { pos = branch.end + nm[0].length; continue; }
        choice.end = branch.end;                             // the '}' that closes the last branch
        pos = branch.end + 1;
        break;
      }
      items.push(choice);
    }
  }
}

function skipSpace(text, pos) {
  while (pos < text.length && /\s/.test(text[pos])) pos++;
  return pos;
}

function match(text, pos) {
  for (const [kind, re] of TOKENS) {
    re.lastIndex = pos;
    const m = re.exec(text);
    if (m) return [kind, m];
  }
  throw new Error(`cannot read the protocol near: ${text.slice(pos, pos + 40).trim()}`);
}

// the first sender each role hears from in a branch (null: the role sends first)
function firstContacts(items, seen = new Map(), visited = new Set()) {
  for (const it of items) {
    if (it.kind === 'msg') {
      if (!seen.has(it.from)) seen.set(it.from, null);
      if (!seen.has(it.to)) seen.set(it.to, it.from);
    } else if (it.kind === 'choice') {
      if (!seen.has(it.at)) seen.set(it.at, null);
      firstContacts(it.branches[0] || [], seen, visited);
    } else if (it.kind === 'rec' || (it.kind === 'continue' && it.rec)) {
      const rec = it.kind === 'rec' ? it : it.rec;
      if (!visited.has(rec)) { visited.add(rec); firstContacts(rec.body, seen, visited); }
    }
  }
  return seen;
}

// the relay messages for one choice: breadth first from the chooser along first contacts
function relay(choice) {
  const first = new Map();
  for (const branch of choice.branches) {
    for (const [role, from] of firstContacts(branch)) if (!first.has(role) || first.get(role) === null) first.set(role, from);
  }
  first.delete(choice.at);
  const sends = [];
  const told = [choice.at];
  for (let i = 0; i < told.length; i++) {
    for (const [role, from] of first) {
      if (from === told[i] && !told.includes(role)) { sends.push([from, role]); told.push(role); }
    }
  }
  return sends;
}

// one label per choice (Undecided, Undecided2, ...): a role that relays the stop for two
// different choices must not have to merge them, so their labels differ
function labelsFor(text, count) {
  const labels = [];
  for (let n = 1; labels.length < count; n++) {
    const label = n === 1 ? LABEL : `${LABEL}${n}`;
    if (!new RegExp(`\\b${label}\\s*\\(`).test(text)) labels.push(label);
  }
  return labels;
}

function collectChoices(items, out = []) {
  for (const it of items) {
    if (it.kind === 'choice') { out.push(it); it.branches.forEach((b) => collectChoices(b, out)); }
    if (it.kind === 'rec') collectChoices(it.body, out);
  }
  return out;
}

// { source, labels, added, skipped } — the protocol with an Undecided branch on every choice
function addBranches(source) {
  const text = mask(source);
  const header = /global\s+protocol\s+\w+\s*\([^)]*\)\s*\{/.exec(text);
  if (!header) throw new Error('no global protocol found');
  const { items } = parseBlock(text, header.index + header[0].length);
  const choices = collectChoices(items);
  const free = labelsFor(text, choices.length);
  const labelOf = new Map();                                 // copies of one choice share a label
  const inserts = [];
  const skipped = [];
  for (const choice of choices) {
    const sends = relay(choice);
    if (!sends.length) { skipped.push(choice.at); continue; }
    const key = text.slice(choice.start, choice.end).replace(/\s+/g, ' ');
    if (!labelOf.has(key)) labelOf.set(key, free[labelOf.size]);
    const label = labelOf.get(key);
    const indent = (/[ \t]*$/.exec(source.slice(source.lastIndexOf('\n', choice.end) + 1, choice.end)) || [''])[0];
    const body = sends.map(([from, to]) => `${indent}  ${label}(reason: String) from ${from} to ${to};`).join('\n');
    inserts.push({ at: choice.end, text: `} or {\n${body}\n${indent}` });
  }
  let out = source;
  for (const ins of inserts.sort((a, b) => b.at - a.at)) out = out.slice(0, ins.at) + ins.text + out.slice(ins.at);
  return { source: out, labels: [...new Set(labelOf.values())], added: inserts.length, skipped };
}

module.exports = { LABEL, addBranches };
