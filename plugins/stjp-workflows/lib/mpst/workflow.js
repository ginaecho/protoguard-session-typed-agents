'use strict';
// Workflows in and out.
//   fromCompiled(workflow)   a ProtoGuard workflow JSON -> the compiler (lib/compile.js)
//                            -> its nuScr text parsed here;
//                            the compiler's own `notices` say which messages are branch notices.
//   fromSteps(workflow)      a workflow JSON read directly, with no honest options and no notices
//                            (a draft as written); it also reads a HIERARCHICAL workflow:
//       "subworkflows": {"Name": {"roles": [...], "steps": [...]}}
//       step {"call": {"workflow": "Name", "roles": {"SubRole": "ParentRole", ...},
//                      "mode": "inline" | "session", "at": "ParentRole"}}
//     mode inline : Scribble `do` (the child runs inside the parent's session; Scribble checks the
//                   whole as one protocol, as Demangeon & Honda's nested protocols when inlined);
//     mode session: a light-global-type call (Chen 2014): `at` opens a new session of the child with
//                   only the child's roles; it must be the last step of its branch.
//   toWorkflow(mod)          a global type back to ProtoGuard workflow JSON (message / decision /
//                            loop / repeat), notices left out (the ProtoGuard compiler adds its own).
const path = require('path');
const { parseModule, clone, toTail } = require('./gtype');

const CORE = process.env.PROTOGUARD_CORE_LIB || path.join(__dirname, '..', '..', 'protoguard-core', 'lib');

function fromCompiled(workflow, options = {}) {
  const { compile } = require(path.join(CORE, 'compile'));
  const r = compile(workflow, null, options);
  if (!r.ok) return { ok: false, errors: r.errors };
  const mod = parseModule(r.source);
  const notices = new Set(Object.keys(r.notices || {}));
  return { ok: true, mod, compiled: r, isNotice: (m) => notices.has(m.label), notices };
}

const ident = (s) => String(s).replace(/[^A-Za-z0-9_]/g, '_').replace(/^([^A-Za-z])/, 'X$1');

function fromSteps(workflow) {
  const mod = { name: ident(workflow.workflow_name || 'Workflow'), decls: [], protocols: {}, order: [] };
  const errors = [];
  const subs = workflow.subworkflows || {};
  const payload = (m) => {
    const f = m.fields && typeof m.fields === 'object' ? Object.entries(m.fields) : [];
    return f.length ? f.map(([k, v]) => `${ident(k)}: ${typeName(v && v.type)}`).join(', ') : (m.content ? 'content: String' : '');
  };
  function steps(list, where) {
    const out = [];
    (list || []).forEach((st, i) => {
      if (st.message) { const m = st.message; out.push({ t: 'msg', label: ident(m.label), payload: payload(m), from: m.from, to: m.to }); return; }
      if (st.decision) {
        const d = st.decision;
        // a branch with "end": true ends the process (the honest stop): nothing after the decision runs on it
        out.push({ t: 'choice', at: d.by, branches: (d.branches || []).map((b, k) => { const bl = steps(b.steps, `${where}/${i}.${k}`); const last = bl[bl.length - 1]; if (b.end && !(last && (last.t === 'continue' || last.t === 'stop'))) bl.push({ t: 'stop' }); return bl; }) });
        return;
      }
      if (st.loop) { out.push({ t: 'rec', name: ident(st.loop.name), max: st.loop.max, body: steps(st.loop.steps, `${where}/${i}`) }); return; }
      if (st.repeat) { out.push({ t: 'continue', name: ident(st.repeat) }); return; }
      if (st.work) return;
      if (st.call) {
        const c = st.call; const child = subs[c.workflow];
        if (!child) { errors.push(`${where}/${i}: no subworkflow ${c.workflow}`); return; }
        const args = (child.roles || []).map((r) => (c.roles || {})[r] || r);
        if ((c.mode || 'inline') === 'session') {
          if (i !== list.length - 1) errors.push(`${where}/${i}: a session call must be the last step of its branch (${c.workflow})`);
          out.push({ t: 'call', proto: ident(c.workflow), args, at: c.at || args[0] });
        } else out.push({ t: 'do', proto: ident(c.workflow), args });
        return;
      }
      errors.push(`${where}/${i}: unknown step ${Object.keys(st).join(',')}`);
    });
    return out;
  }
  const rootRoles = new Set();
  const body = steps(workflow.steps, 'steps');
  mod.protocols[mod.name] = { name: mod.name, roles: [], aux: false, body }; mod.order.push(mod.name);
  for (const [name, child] of Object.entries(subs)) {
    const n = ident(name);
    // a child called in session mode anywhere is a session of its own; otherwise it is aux (inlined)
    const sessionMode = JSON.stringify(workflow).includes(`"workflow":"${name}"`) && hasSessionCall(workflow, name);
    mod.protocols[n] = { name: n, roles: child.roles || [], aux: !sessionMode, body: steps(child.steps, `subworkflows.${name}`) };
    mod.order.push(n);
  }
  const { rolesIn } = require('./gtype');
  mod.protocols[mod.name].roles = rolesIn(body);
  void rootRoles;
  return { ok: errors.length === 0, errors, mod };
}
function hasSessionCall(node, name) {
  if (!node || typeof node !== 'object') return false;
  if (node.call && node.call.workflow === name && node.call.mode === 'session') return true;
  return Object.values(node).some((v) => hasSessionCall(v, name));
}
function typeName(t) {
  if (Array.isArray(t)) return 'String';
  const m = { Money: 'Double', Int: 'Int', Integer: 'Int', Number: 'Double', Float: 'Double', Double: 'Double', Bool: 'Bool', Boolean: 'Bool' };
  return m[t] || 'String';
}

// a global type back to a ProtoGuard workflow (calls and `do` are inlined: the core has no sub-workflows)
function toWorkflow(modIn, { name, isNotice = (m) => Boolean(m.notice), loopMax = {} } = {}) {
  const { inlineDo } = require('./project');
  const mod = clone(modIn);
  const root = mod.order.find((n) => !mod.protocols[n].aux);
  const expandCalls = (block, stack = []) => block.flatMap((s) => {
    if (s.t === 'call') { if (stack.includes(s.proto)) throw new Error('recursive call'); const P = mod.protocols[s.proto]; const sub = {}; P.roles.forEach((r, k) => { sub[r] = s.args[k] || r; }); return expandCalls(inlineDo(mod, P.body.map((x) => x), {}, []).map((x) => rename(x, sub)), [...stack, s.proto]); }
    if (s.t === 'choice') return [{ ...s, branches: s.branches.map((b) => expandCalls(b, stack)) }];
    if (s.t === 'rec') return [{ ...s, body: expandCalls(s.body, stack) }];
    return [s];
  });
  const body = toTail(expandCalls(inlineDo(mod, mod.protocols[root].body)));
  const steps = (block) => block.flatMap((s) => {
    if (s.t === 'msg') {
      if (isNotice(s)) return [];
      const fields = {};
      for (const part of String(s.payload || '').split(',').map((x) => x.trim()).filter(Boolean)) {
        const [k, t] = part.includes(':') ? part.split(':').map((x) => x.trim()) : [`value${Object.keys(fields).length + 1}`, part];
        if (k === 'note' || k === 'content') continue;
        fields[k] = { type: t === 'Double' ? 'Money' : t === 'Int' ? 'Int' : 'Text', source: 'material' };
      }
      return [{ message: { from: s.from, to: s.to, label: s.label, content: `${s.label} from ${s.from} to ${s.to}`, ...(Object.keys(fields).length ? { fields } : {}) } }];
    }
    if (s.t === 'choice') {
      return [{ decision: { by: s.at, branches: s.branches.map((b, k) => {
        const first = b.find((x) => x.t === 'msg' && !isNotice(x));
        const ends = b.length && b[b.length - 1].t === 'stop';
        return { when: first ? `${s.at} goes on with ${first.label}` : `branch ${k + 1}`, steps: steps(b), ...(ends ? { end: true } : {}) };
      }) } }];
    }
    if (s.t === 'rec') return [{ loop: { name: s.name, max: loopMax[s.name] || s.max || 3, steps: steps(s.body) } }];
    if (s.t === 'continue') return [{ repeat: s.name }];
    return [];
  });
  return { workflow_name: name || root, steps: steps(body) };
}
function rename(s, sub) {
  const S = (r) => sub[r] || r;
  if (s.t === 'msg') return { ...s, from: S(s.from), to: S(s.to) };
  if (s.t === 'choice') return { ...s, at: S(s.at), branches: s.branches.map((b) => b.map((x) => rename(x, sub))) };
  if (s.t === 'rec') return { ...s, body: s.body.map((x) => rename(x, sub)) };
  if (s.t === 'call') return { ...s, at: S(s.at), args: s.args.map(S) };
  return s;
}

module.exports = { fromCompiled, fromSteps, toWorkflow, CORE };
