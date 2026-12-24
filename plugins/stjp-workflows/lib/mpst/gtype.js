'use strict';
// Global types as a small tree, read from Scribble or nuScr text and written back.
//
// A module holds named protocols. A protocol's body is a block: a list of statements.
//   {t:'msg', label, payload, from, to, notice?}   one message; `notice` marks a branch notice
//   {t:'choice', at, branches:[block, ...]}        the role `at` picks one branch
//   {t:'rec', name, body:block}                    a loop; `continue name` goes back to its start
//   {t:'continue', name}
//   {t:'do', proto, args:[role, ...]}              Scribble `do`: the sub-protocol runs inside the
//                                                  same session (Scribble inlines it to check it)
//   dialect 'nuscr-check': nuScr's syntax with calls as comments (one session checked on its own)
//   {t:'call', proto, args:[role, ...], at}        a light-global-type call (Chen, PLACES 2014): the
//                                                  role `at` opens a NEW session of `proto` and this
//                                                  session ends here; only the invited roles take part
//   {t:'note', text}                               a `// @...` comment kept in place (no meaning)
// Statements after a choice or a loop are allowed (Scribble); toTail() copies them into every
// branch, the form nuScr and the ProtoGuard compiler use.

class ParseError extends Error {}

function tokenize(src) {
  const toks = []; let i = 0; let line = 1;
  const push = (k, v) => toks.push({ k, v, line });
  while (i < src.length) {
    const c = src[i];
    if (c === '\n') { line++; i++; continue; }
    if (/\s/.test(c)) { i++; continue; }
    if (src.startsWith('//', i)) {
      const j = src.indexOf('\n', i); const text = src.slice(i + 2, j < 0 ? src.length : j).trim();
      if (text === '@stop') push('stop', text); else if (text.startsWith('@')) push('note', text);
      i = j < 0 ? src.length : j; continue;
    }
    if (src.startsWith('/*', i)) { const j = src.indexOf('*/', i + 2); line += (src.slice(i, j).match(/\n/g) || []).length; i = j < 0 ? src.length : j + 2; continue; }
    if (src.startsWith('(*', i)) { const j = src.indexOf('*)', i + 2); line += (src.slice(i, j).match(/\n/g) || []).length; i = j < 0 ? src.length : j + 2; continue; }
    if (c === '"') { const j = src.indexOf('"', i + 1); push('str', src.slice(i + 1, j)); i = j + 1; continue; }
    if (c === '<') { const j = src.indexOf('>', i); push('angle', src.slice(i + 1, j)); i = j + 1; continue; }
    if (/[A-Za-z_]/.test(c)) { let j = i; while (j < src.length && /[A-Za-z0-9_.]/.test(src[j])) j++; push('id', src.slice(i, j)); i = j; continue; }
    if (/[0-9]/.test(c)) { let j = i; while (j < src.length && /[0-9.]/.test(src[j])) j++; push('num', src.slice(i, j)); i = j; continue; }
    push('p', c); i++;
  }
  return toks;
}

// a model often wraps its answer in a markdown fence: keep what is inside the first fence
function stripFences(src) {
  const m = String(src).match(/```[a-zA-Z]*\n([\s\S]*?)```/);
  return m ? m[1] : String(src).replace(/^\s*```[a-zA-Z]*\s*$/gm, '');
}
function parse(src) {
  const toks = tokenize(stripFences(src)); let p = 0;
  const peek = (o = 0) => toks[p + o] || { k: 'eof', v: '', line: -1 };
  const err = (m) => { throw new ParseError(`line ${peek().line}: ${m} (at "${peek().v}")`); };
  const eat = (v) => { if (peek().v !== v) err(`expected "${v}"`); return toks[p++]; };
  const id = () => { if (peek().k !== 'id') err('expected a name'); return toks[p++].v; };
  const skipTo = (v) => { while (peek().k !== 'eof' && peek().v !== v) p++; p++; };
  const mod = { name: null, decls: [], protocols: {}, order: [] };
  while (peek().k !== 'eof') {
    const t = peek();
    if (t.k === 'note' || t.k === 'stop') { p++; continue; }
    if (t.v === 'module') { p++; mod.name = id(); eat(';'); continue; }
    if (t.v === 'type' || t.v === 'data' || t.v === 'sig' || t.v === 'import') {
      const s = p; skipTo(';'); mod.decls.push(toks.slice(s, p).map(tokText).join(' ').replace(/ ;$/, ';')); continue;
    }
    let aux = false;
    while (['aux', 'explicit'].includes(peek().v)) { if (peek().v === 'aux') aux = true; p++; }
    if (peek().v !== 'global') err('expected "global protocol"');
    p++; eat('protocol');
    const name = id(); eat('(');
    const roles = [];
    while (peek().v !== ')') { if (peek().v === 'role') p++; if (peek().v === 'new') p++; roles.push(id()); if (peek().v === ',') p++; }
    eat(')');
    const body = block();
    mod.protocols[name] = { name, roles, aux, body };
    mod.order.push(name);
  }
  return mod;

  function block() {
    eat('{'); const out = [];
    while (peek().v !== '}') { if (peek().k === 'eof') err('unclosed {'); out.push(stmt()); }
    eat('}'); return out;
  }
  function stmt() {
    const t = peek();
    if (t.k === 'note') { p++; return { t: 'note', text: t.v }; }
    if (t.k === 'stop') { p++; return { t: 'stop' }; }
    if (t.v === 'choice' && peek(1).v === 'at') { p += 2; const at = id(); const branches = [block()]; while (peek().v === 'or') { p++; branches.push(block()); } return { t: 'choice', at, branches }; }
    if (t.v === 'rec') { p++; const name = id(); return { t: 'rec', name, body: block() }; }
    if (t.v === 'continue') { p++; const name = id(); eat(';'); return { t: 'continue', name }; }
    if (t.v === 'do' || t.v === 'call') {
      p++; const proto = id(); eat('('); const args = [];
      while (peek().v !== ')') { args.push(id()); if (peek().v === ',') p++; }
      eat(')'); let at = null;
      if (t.v === 'call') { eat('at'); at = id(); }
      eat(';'); return t.v === 'do' ? { t: 'do', proto, args } : { t: 'call', proto, args, at };
    }
    if (t.v === 'par' || t.v === 'interruptible') err(`"${t.v}" is not supported`);
    // message: Label(payload) from A to B[, C];   (Scribble allows an empty label: (T) from A to B)
    let label = '';
    if (peek().k === 'id' && peek(1).v === '(') label = id();
    eat('('); let depth = 1; const pay = [];
    while (depth > 0) { const x = toks[p++]; if (!x) err('unclosed ('); if (x.v === '(') depth++; if (x.v === ')') depth--; if (depth > 0) pay.push(x); }
    eat('from'); const from = id(); eat('to'); const to = [id()];
    while (peek().v === ',') { p++; to.push(id()); }
    eat(';');
    const payload = joinPayload(pay);
    if (to.length === 1) return { t: 'msg', label, payload, from, to: to[0] };
    return { t: 'multi', msgs: to.map((r) => ({ t: 'msg', label, payload, from, to: r })) };
  }
}
const tokText = (x) => (x.k === 'str' ? `"${x.v}"` : x.k === 'angle' ? `<${x.v}>` : x.v);
function joinPayload(toks) {
  let s = '';
  for (const x of toks) {
    if (x.v === ',') s += ', '; else if (x.v === ':') s += ': '; else s += tokText(x);
  }
  return s.trim();
}
// a multicast `from A to B, C` is two messages in a row
function flattenMulti(block) {
  const out = [];
  for (const s of block) {
    if (s.t === 'multi') out.push(...s.msgs);
    else if (s.t === 'choice') out.push({ ...s, branches: s.branches.map(flattenMulti) });
    else if (s.t === 'rec') out.push({ ...s, body: flattenMulti(s.body) });
    else out.push(s);
  }
  return out;
}
function parseModule(src) {
  const m = parse(src);
  for (const n of m.order) m.protocols[n].body = flattenMulti(m.protocols[n].body);
  return m;
}

// ---- walking -----------------------------------------------------------------------------
function* stmts(block) {
  for (const s of block) {
    yield s;
    if (s.t === 'choice') for (const b of s.branches) yield* stmts(b);
    if (s.t === 'rec') yield* stmts(s.body);
  }
}
const msgs = (block) => [...stmts(block)].filter((s) => s.t === 'msg');
// the roles that send, receive or decide in a block (a role that only opens a session is not one)
function participants(block) {
  const out = new Set();
  for (const s of stmts(block)) { if (s.t === 'msg') { out.add(s.from); out.add(s.to); } if (s.t === 'choice') out.add(s.at); if (s.t === 'do') s.args.forEach((a) => out.add(a)); }
  return [...out];
}
function rolesIn(block, mod, seen = new Set()) {
  const out = new Set();
  for (const s of stmts(block)) {
    if (s.t === 'msg') { out.add(s.from); out.add(s.to); }
    if (s.t === 'choice') out.add(s.at);
    if (s.t === 'do') for (const a of s.args) out.add(a);
    if (s.t === 'call') out.add(s.at);   // the invited roles join the called session, not this one
  }
  return [...out];
}
const clone = (x) => JSON.parse(JSON.stringify(x));
// the loop names a block uses but does not bind (a block with none can be moved anywhere)
function freeVars(block, bound = new Set()) {
  const out = new Set();
  for (const s of block) {
    if (s.t === 'continue' && !bound.has(s.name)) out.add(s.name);
    if (s.t === 'choice') for (const b of s.branches) for (const v of freeVars(b, bound)) out.add(v);
    if (s.t === 'rec') for (const v of freeVars(s.body, new Set([...bound, s.name]))) out.add(v);
  }
  return out;
}

// tail form: nothing follows a choice or a loop in a block (it is copied into the branches /
// into the places where the loop body ends without `continue`)
function toTail(block, rest = []) {
  const out = [];
  for (let i = 0; i < block.length; i++) {
    const s = block[i]; const after = block.slice(i + 1).concat(rest);
    if (s.t === 'choice') { out.push({ ...s, branches: s.branches.map((b) => toTail(b, after)) }); return out; }
    if (s.t === 'rec') { out.push({ ...s, body: toTail(s.body, after) }); return out; }
    if (s.t === 'continue' || s.t === 'stop') { out.push(s); return out; }
    out.push(s);
  }
  return out.concat(rest.length ? toTail(rest) : []);
}

// ---- writing ------------------------------------------------------------------------------
// dialect 'nuscr': Label(x: T) payloads as read; dialect 'scribble': payload types only, and the
// module declares every type it uses (Scribble 0.4 needs a declaration for each type name)
function payloadTypes(payload) {
  if (!payload) return [];
  return payload.split(',').map((x) => x.trim()).filter(Boolean).map((x) => (x.includes(':') ? x.split(':')[1].trim() : x));
}
// words Scribble's grammar reserves: a label spelled like one is written with a trailing underscore
const SCRIBBLE_KEYWORDS = new Set(['accept', 'request', 'connect', 'disconnect', 'wrap', 'role', 'from', 'to', 'choice', 'at', 'or',
  'rec', 'continue', 'do', 'type', 'sig', 'global', 'local', 'protocol', 'module', 'import', 'aux', 'explicit', 'interruptible',
  'by', 'with', 'throws', 'catches', 'par', 'and', 'as', 'data', 'self', 'new', 'end', 'catch', 'throw', 'spawn', 'instantiates']);
const scrLabel = (l, dialect) => (dialect === 'scribble' && SCRIBBLE_KEYWORDS.has(l) ? `${l}_` : l);
function renderBlock(block, dialect, ind) {
  const pad = '  '.repeat(ind); const out = [];
  for (const s of block) {
    if (s.t === 'note') out.push(`${pad}// ${s.text}`);
    else if (s.t === 'msg') {
      const pay = dialect === 'scribble' ? payloadTypes(s.payload).join(', ') : s.payload;
      out.push(`${pad}${scrLabel(s.label, dialect)}(${pay}) from ${s.from} to ${s.to};`);
    } else if (s.t === 'choice') {
      out.push(`${pad}choice at ${s.at} {`);
      s.branches.forEach((b, i) => { if (i) out.push(`${pad}} or {`); out.push(...renderBlock(b, dialect, ind + 1)); });
      out.push(`${pad}}`);
    } else if (s.t === 'rec') { out.push(`${pad}rec ${s.name} {`, ...renderBlock(s.body, dialect, ind + 1), `${pad}}`); }
    else if (s.t === 'continue') out.push(`${pad}continue ${s.name};`);
    else if (s.t === 'stop') out.push(`${pad}// @stop`);
    else if (s.t === 'do') out.push(`${pad}do ${s.proto}(${s.args.join(', ')});`);
    else if (s.t === 'call') {
      // a session call is not Scribble: in Scribble each session is its own global protocol, so the
      // call is written as a comment there (the calling session ends at this point)
      if (dialect === 'scribble' || dialect === 'nuscr-check') out.push(`${pad}// @call ${s.proto}(${s.args.join(', ')}) at ${s.at}`);
      else out.push(`${pad}call ${s.proto}(${s.args.join(', ')}) at ${s.at};`);
    }
  }
  return out;
}
function renderProtocol(proto, dialect = 'nuscr', { roles } = {}) {
  const rs = roles || proto.roles;
  const head = `${proto.aux ? 'aux ' : ''}global protocol ${proto.name}(${rs.map((r) => `role ${r}`).join(', ')}) {`;
  return [head, ...renderBlock(proto.body, dialect, 1), '}'].join('\n');
}
const BUILTIN = { String: 'java.lang.String', Double: 'java.lang.Double', Int: 'java.lang.Integer', Integer: 'java.lang.Integer',
  Bool: 'java.lang.Boolean', Boolean: 'java.lang.Boolean', Date: 'java.lang.String', Money: 'java.lang.Double', Long: 'java.lang.Long' };
function renderModule(mod, dialect = 'nuscr', { name } = {}) {
  const out = [];
  if (dialect === 'scribble') {
    out.push(`module ${name || mod.name || 'M'};`);
    const types = new Set();
    for (const n of mod.order) for (const m of msgs(mod.protocols[n].body)) for (const t of payloadTypes(m.payload)) types.add(t);
    const declared = new Set(mod.decls.map((d) => (d.match(/ as (\w+);?$/) || [])[1]).filter(Boolean));
    // Scribble 0.4.3 knows `type`, not the newer `data`: with `data` it skips the protocol and stays
    // silent, which reads as a pass
    for (const d0 of mod.decls) {
      if (d0.startsWith('import')) continue;
      const d = d0.replace(/^data\b/, 'type');
      out.push(d.endsWith(';') ? d : `${d};`);
    }
    for (const t of [...types].sort()) if (!declared.has(t)) out.push(`type <java> "${BUILTIN[t] || 'java.lang.Object'}" from "rt.jar" as ${t};`);
    out.push('');
  }
  for (const n of mod.order) out.push(renderProtocol(mod.protocols[n], dialect), '');
  return out.join('\n');
}

// Chen 2014, Definition 1: r1 -> r2 : l() is redundant in a context made only of branchings (no
// recursion around it) when it carries no value (unit) and is not one of several labels a branching
// offers. Here: a message with an empty payload, not inside a loop, and not the first message of a
// choice branch from the chooser (that message IS the branching's label). Marks them as notices.
function markChenRedundant(modIn) {
  const mod = clone(modIn); let n = 0;
  const walk = (block, inRec, chooser) => block.forEach((s, i) => {
    if (s.t === 'msg' && !s.payload && !inRec && !(i === 0 && chooser && s.from === chooser)) { s.notice = true; s.chen = true; n++; }
    if (s.t === 'choice') s.branches.forEach((b) => walk(b, inRec, s.at));
    if (s.t === 'rec') walk(s.body, true, null);
  });
  for (const name of mod.order) walk(mod.protocols[name].body, false, null);
  return { mod, marked: n };
}

module.exports = { ParseError, markChenRedundant, stripFences, participants, parseModule, renderModule, renderProtocol, renderBlock, toTail, stmts, msgs, rolesIn,
  freeVars, clone, payloadTypes, SCRIBBLE_KEYWORDS };
